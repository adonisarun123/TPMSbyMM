"""The browser asks the API's permission (a CORS preflight) before every PUT, PATCH or JSON POST from the
two websites. A method missing from the API's list fails in the browser only; calls from tests and
scripts don't preflight, so this checks every method the websites' code uses."""

import re
from pathlib import Path

import pytest

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
SOURCES = [FRONTEND / "pms-web" / "src" / "api.ts", FRONTEND / "booking-web" / "src" / "api.ts"]


def _methods_used() -> set[str]:
    found = {"GET", "POST"}
    for source in SOURCES:
        if source.exists():
            found |= set(re.findall(r'method:\s*"([A-Z]+)"', source.read_text(encoding="utf-8")))
    return found


@pytest.mark.parametrize("method", sorted(_methods_used()))
@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://localhost:5174"])
def test_preflight_allows_every_method_the_websites_use(client, method, origin):
    response = client.options("/api/patients/00000000-0000-0000-0000-000000000000", headers={
        "Origin": origin, "Access-Control-Request-Method": method,
        "Access-Control-Request-Headers": "authorization,content-type",
    })
    assert response.status_code == 200, f"{method} from {origin}: {response.text}"
    assert method in response.headers["access-control-allow-methods"]


def test_the_frontend_sources_were_found():
    # If the frontend moves, the test above would quietly check only GET and POST.
    assert all(source.exists() for source in SOURCES)
    assert "PATCH" in _methods_used()
