"""Build and send the digest email with SES (v2 API)."""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape
from typing import Sequence

from .models import Job

_OLDEST = datetime.min.replace(tzinfo=timezone.utc)


def sort_jobs(jobs: Sequence[Job]) -> list[Job]:
    """Newest first; jobs without a date go last; then company and title."""
    return sorted(
        jobs,
        key=lambda j: (-(j.posted_at or _OLDEST).timestamp(), j.company.lower(), j.title.lower()),
    )


def _date(job: Job) -> str:
    return job.posted_at.strftime("%Y-%m-%d") if job.posted_at else "unknown"


def build_subject(jobs: Sequence[Job]) -> str:
    companies = sorted({j.company for j in jobs})
    names = ", ".join(companies[:3]) + (f" +{len(companies) - 3}" if len(companies) > 3 else "")
    noun = "posting" if len(jobs) == 1 else "postings"
    return f"job-alert: {len(jobs)} new {noun} ({names})"


def build_bodies(jobs: Sequence[Job], max_jobs: int, failed_sources: Sequence[str] = ()) -> tuple[str, str]:
    ordered = sort_jobs(jobs)
    shown, hidden = ordered[:max_jobs], len(ordered) - max_jobs

    text_lines = [f"{len(jobs)} new matching job posting(s):", ""]
    rows = []
    for j in shown:
        text_lines += [
            f"- {j.title} | {j.company}",
            f"  {j.location_display} | posted {_date(j)}",
            f"  {j.url or '(no link)'}",
            "",
        ]
        link = f'<a href="{escape(j.url, quote=True)}">{escape(j.title)}</a>' if j.url else escape(j.title)
        rows.append(
            "<tr>"
            f"<td style='padding:6px 10px'>{link}</td>"
            f"<td style='padding:6px 10px'>{escape(j.company)}</td>"
            f"<td style='padding:6px 10px'>{escape(j.location_display)}</td>"
            f"<td style='padding:6px 10px;white-space:nowrap'>{_date(j)}</td>"
            "</tr>"
        )

    footer_text, footer_html = [], []
    if hidden > 0:
        footer_text.append(f"...and {hidden} more not listed (raise settings.max_jobs_per_email to see all).")
        footer_html.append(f"<p>…and {hidden} more not listed.</p>")
    if failed_sources:
        failed = ", ".join(failed_sources)
        footer_text.append(f"Could not check this run: {failed}. See CloudWatch Logs.")
        footer_html.append(f"<p style='color:#a15c00'>Could not check this run: {escape(failed)}.</p>")

    text = "\n".join(text_lines + footer_text)
    html = (
        "<html><body style='font-family:system-ui,sans-serif'>"
        f"<p>{len(jobs)} new matching job posting(s):</p>"
        "<table style='border-collapse:collapse' border='1'>"
        "<tr><th style='padding:6px 10px'>Title</th><th style='padding:6px 10px'>Company</th>"
        "<th style='padding:6px 10px'>Location</th><th style='padding:6px 10px'>Posted</th></tr>"
        + "".join(rows)
        + "</table>"
        + "".join(footer_html)
        + "<p style='color:#777;font-size:12px'>Sent by job-alert.</p></body></html>"
    )
    return text, html


class SesNotifier:
    def __init__(self, ses_client, sender: str, recipient: str, max_jobs: int = 50):
        """`ses_client` is a boto3 'sesv2' client."""
        self.ses = ses_client
        self.sender = sender
        self.recipient = recipient
        self.max_jobs = max_jobs

    def send_digest(self, jobs: Sequence[Job], failed_sources: Sequence[str] = ()) -> str:
        text, html = build_bodies(jobs, self.max_jobs, failed_sources)
        resp = self.ses.send_email(
            FromEmailAddress=self.sender,
            Destination={"ToAddresses": [self.recipient]},
            Content={
                "Simple": {
                    "Subject": {"Data": build_subject(jobs), "Charset": "UTF-8"},
                    "Body": {
                        "Text": {"Data": text, "Charset": "UTF-8"},
                        "Html": {"Data": html, "Charset": "UTF-8"},
                    },
                }
            },
        )
        return resp.get("MessageId", "")
