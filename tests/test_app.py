"""The Streamlit app: login screen, wrong password, a question with a cited answer."""
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def _login(at, user, pw):
    at.text_input[0].input(user)
    at.text_input[1].input(pw)
    at.button[0].click()
    return at.run()


def test_login_and_ask(built):
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert "Change-control evidence assistant" in at.title[0].value
    _login(at, "auditor", "wrong")
    assert at.error and "Wrong username or password" in at.error[0].value
    _login(at, "auditor", "Audit#2026")
    assert at.session_state.user.username == "auditor"
    at.text_input[0].input("Show the evidence chain for payments-api release 4.3.0").run()
    text = " ".join(m.value for m in at.markdown)
    assert "payments-api 4.3.0" in text and "self-approval" in text and "[1]" in text
    assert not at.exception


def test_release_manager_dashboard_scope(built):
    at = AppTest.from_file(APP, default_timeout=60).run()
    _login(at, "release_mgr", "Release#2026")
    df = at.dataframe[0].value
    assert len(df) == 8 and not df["Deployment"].str.contains("core-ledger").any()
