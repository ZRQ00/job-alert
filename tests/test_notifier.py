from datetime import datetime, timezone

from job_alert.models import Job
from job_alert.notifier import build_bodies, build_subject, sort_jobs


def job(job_id, title="Software Engineer", company="Stripe", day=None, url="https://x/{id}", **kw):
    return Job(
        "greenhouse", company.lower(), company, job_id, title, url.format(id=job_id),
        posted_at=datetime(2026, 12, day, tzinfo=timezone.utc) if day else None, **kw,
    )


def test_sort_newest_first_undated_last():
    jobs = [job("a", day=1), job("b"), job("c", day=10)]
    assert [j.job_id for j in sort_jobs(jobs)] == ["c", "a", "b"]


def test_subject():
    assert build_subject([job("1")]) == "job-alert: 1 new posting (Stripe)"
    many = [job(str(i), company=c) for i, c in enumerate(["A", "B", "C", "D", "D"])]
    assert build_subject(many) == "job-alert: 5 new postings (A, B, C +1)"


def test_body_has_required_fields():
    j = job("1", title="Software Engineer, New Grad", day=5, locations=("New York, NY",))
    text, html = build_bodies([j], max_jobs=50)
    for part in ("Software Engineer, New Grad", "Stripe", "New York, NY", "2026-12-05", "https://x/1"):
        assert part in text
        assert part in html


def test_html_is_escaped():
    j = job("1", title="<script>alert(1)</script> Engineer", url='https://x/"><b>')
    _, html = build_bodies([j], max_jobs=50)
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert 'href="https://x/&quot;&gt;&lt;b&gt;"' in html


def test_cap_and_failed_sources_footer():
    jobs = [job(str(i), day=1 + i) for i in range(5)]
    text, html = build_bodies(jobs, max_jobs=2, failed_sources=["lever/acme"])
    assert text.count("https://x/") == 2
    assert "and 3 more" in text and "3 more" in html
    assert "lever/acme" in text and "lever/acme" in html


def test_missing_url_and_date():
    text, html = build_bodies([job("1", url="")], max_jobs=10)
    assert "(no link)" in text and "posted unknown" in text
    assert "<a " not in html
