"""Create Jira Cloud issues with the REST API (v3)."""
import httpx

from .config import get_settings


class JiraNotConfigured(Exception):
    pass


def _adf(text: str) -> dict:
    """Jira v3 needs descriptions in Atlassian Document Format."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": para}]}
            for para in text.split("\n\n")
            if para.strip()
        ],
    }


def is_configured() -> bool:
    s = get_settings()
    return all([s.jira_base_url, s.jira_email, s.jira_api_token, s.jira_project_key])


def create_issue(summary: str, description: str) -> dict:
    s = get_settings()
    if not is_configured():
        raise JiraNotConfigured("Jira is not connected yet. Add the JIRA_* settings to enable tickets.")
    base = s.jira_base_url.rstrip("/")
    payload = {
        "fields": {
            "project": {"key": s.jira_project_key},
            "summary": summary[:250],
            "description": _adf(description[:30000]),
            "issuetype": {"name": s.jira_issue_type},
            "labels": ["nexaops-copilot"],
        }
    }
    resp = httpx.post(f"{base}/rest/api/3/issue", json=payload, auth=(s.jira_email, s.jira_api_token), timeout=20)
    if resp.status_code >= 300:
        raise RuntimeError(f"Jira returned {resp.status_code}: {resp.text[:300]}")
    key = resp.json()["key"]
    return {"key": key, "url": f"{base}/browse/{key}"}
