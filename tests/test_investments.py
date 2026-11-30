"""Login safety for the HL client, against a fake HL (no network)."""
import tempfile
from pathlib import Path
from unittest import mock

from investments import hl

STAGE1 = '<form><input name="hl_vt" value="t1"></form>'
def stage2(asked=(1, 3, 5), boxes=6):
    cells = "".join(f'<div class="{"secure-number-container__label" if i in asked else "secure-number-grey-box"}"></div>'
                    for i in range(boxes))
    return f'<input name="hl_vt" value="t2"><div class="secure-number-container">{cells}</div>'


QUEUE = "<script>document.location.href = decodeURIComponent('%2F%3Fc%3Dhluk%26e%3Dhlwaiting');</script>"


class Resp:
    def __init__(self, url, text=""):
        self.url, self.text = (url if "://" in url else "https://online.hl.co.uk/" + url), text
    def raise_for_status(self):
        pass


class FakeSession:
    def __init__(self, stage1_to="my-accounts/login-step-two", stage2_page=None, stage2_to="my-accounts",
                 login_page=STAGE1):
        self.posts = []
        self.stage1_to, self.stage2_page, self.stage2_to = stage1_to, stage2_page or stage2(), stage2_to
        self.login_page = login_page  # None: the page doesn't load at all
        self.cookies = mock.MagicMock()
        self.headers = {}
    def get(self, url, **kw):
        if self.login_page is None:
            raise hl.requests.ConnectionError("network is down")
        if self.login_page in ("queue", "queued"):  # Queue-it waiting room: passes through, or really queued
            if url.startswith("https://queue.hl.co.uk/?c=hluk&e=hlwaiting") and self.login_page == "queue":
                return Resp("my-accounts/login-step-one?queueittoken=x", STAGE1)
            return Resp("https://queue.hl.co.uk/?c=hluk&e=hlwaitingroom", QUEUE)
        return Resp("my-accounts/login-step-one", self.login_page)
    def post(self, url, data, **kw):
        self.posts.append(data)
        if url.endswith("login-step-one"):
            return Resp(self.stage1_to, self.stage2_page)
        return Resp(self.stage2_to, "")


def client(session, tmp):
    hl.DATA, hl.HALT, hl.COOKIES = tmp, tmp / "HALTED", tmp / "cookies.txt"
    c = hl.HL.__new__(hl.HL)
    c.s = session
    c._save = lambda: None
    return c


CREDS = hl.Credentials.checked("sid", "01/02/1999", "pw", "123456")


def expect(exc, fn):
    try:
        fn()
    except exc:
        return
    raise AssertionError(f"expected {exc.__name__}")


def run():
    # malformed credentials never reach the network
    for bad in (("", "01/02/1999", "pw", "123456"), ("sid", "01/02/1999", "pw", "12345"),
                ("sid", "1999", "pw", "123456"), ("sid", "01/02/1999", "", "123456")):
        expect(ValueError, lambda: hl.Credentials.checked(*bad))
    assert CREDS.dob == "010299"
    # what setup stores must load back unchanged (this once failed: stored DDMMYY was re-parsed as typed input)
    for typed in ("17/10/2002", "01/02/1999", "31/12/1985"):
        stored = hl.Credentials.checked("sid", typed, "pw", "123456")
        assert hl.Credentials.from_stored("sid", stored.dob, "pw", "123456") == stored, typed
    expect(ValueError, lambda: hl.Credentials.from_stored("sid", "993102", "pw", "123456"))

    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        # happy path: digits 2, 4, 6 of the secure number are sent
        s = FakeSession(); client(s, tmp).login(CREDS)
        assert s.posts[1]["secure-number[1]"] == "2" and s.posts[1]["secure-number[3]"] == "6", s.posts[1]
        assert not hl.HALT.exists()

        # HL now lands on the portfolio overview after stage 2; that's a success too
        s = FakeSession(stage2_to="my-accounts/portfolio_overview"); client(s, tmp).login(CREDS)
        assert not hl.HALT.exists()
        # ...but an unknown page after stage 2 still halts
        s = FakeSession(stage2_to="my-accounts/verify-device")
        expect(hl.Halted, lambda: client(s, tmp).login(CREDS))
        hl.HALT.unlink()

        # stage 1 rejected -> halt, and the next automatic login sends nothing at all
        s = FakeSession(stage1_to="my-accounts/login-step-one")
        expect(hl.Halted, lambda: client(s, tmp).login(CREDS))
        assert len(s.posts) == 1 and hl.HALT.exists()
        s2 = FakeSession()
        expect(hl.Halted, lambda: client(s2, tmp).login(CREDS))
        assert s2.posts == [], "must not touch HL while halted"
        hl.HALT.unlink()

        # ambiguous secure-number page -> the password is never submitted
        for page in (stage2(asked=(1, 3)), stage2(boxes=8), "<input name='hl_vt' value='x'><p>new 2FA step</p>"):
            s = FakeSession(stage2_page=page)
            expect(hl.Halted, lambda: client(s, tmp).login(CREDS))
            assert len(s.posts) == 1, "stage 2 must not be posted"
            hl.HALT.unlink()

        # wrong password -> halt after exactly one stage-2 attempt
        s = FakeSession(stage2_to="my-accounts/login-step-two")
        expect(hl.Halted, lambda: client(s, tmp).login(CREDS))
        assert len(s.posts) == 2 and hl.HALT.exists()

        # a manual login is allowed to clear the halt
        s = FakeSession(); client(s, tmp).login(CREDS, manual=True)
        assert not hl.HALT.exists()

        # an unusable login page (maintenance page, network not up after boot) sends nothing and doesn't halt...
        for page in ("<title>Down for maintenance</title>", None):
            s = FakeSession(login_page=page)
            expect(hl.NotSent, lambda: client(s, tmp).login(CREDS))
            assert s.posts == [] and not hl.HALT.exists()
        # the Queue-it waiting room: followed once to the real form when it lets us through; a real queue sends nothing
        s = FakeSession(login_page="queue"); client(s, tmp).login(CREDS)
        assert len(s.posts) == 2 and not hl.HALT.exists()
        s = FakeSession(login_page="queued")
        expect(hl.NotSent, lambda: client(s, tmp).login(CREDS))
        assert s.posts == [] and not hl.HALT.exists()
        # ...a good page resets the count...
        client(FakeSession(), tmp).login(CREDS)
        assert hl.HL.not_sent == 0
        # ...but MAX_NOT_SENT in a row halts (HL probably changed the page), still without sending anything
        s = FakeSession(login_page="<p>new login page</p>")
        for _ in range(hl.MAX_NOT_SENT - 1):
            expect(hl.NotSent, lambda: client(s, tmp).login(CREDS))
        expect(hl.Halted, lambda: client(s, tmp).login(CREDS))
        assert s.posts == [] and hl.HALT.exists()
        hl.HALT.unlink()

        # a login the network cut off: one automatic retry, after the wait, and never a second
        expect(hl.Halted, lambda: hl._halt("login interrupted", retry_once=True))
        assert not hl.take_retry(), "not before RETRY_AFTER_S"
        later = hl.time.time() + hl.RETRY_AFTER_S + 1
        with mock.patch.object(hl.time, "time", return_value=later):
            assert hl.take_retry() and not hl.HALT.exists(), "the one retry lifts the halt"
            assert not hl.take_retry(), "used up"
        expect(hl.Halted, lambda: hl._halt("login interrupted again", retry_once=True))
        with mock.patch.object(hl.time, "time", return_value=later + hl.RETRY_AFTER_S + 1):
            assert not hl.take_retry() and hl.HALT.exists(), "the retry failing too waits for a person"
        # HL rejecting the details never gets a retry
        hl.recovered(); hl.HALT.unlink()
        expect(hl.Halted, lambda: client(FakeSession(stage1_to="my-accounts/login-step-one"), tmp).login(CREDS))
        with mock.patch.object(hl.time, "time", return_value=later):
            assert not hl.take_retry() and hl.HALT.exists()
        # a refresh that works gives the allowance back
        hl.HALT.unlink(); hl.recovered()
        expect(hl.Halted, lambda: hl._halt("login interrupted", retry_once=True))
        with mock.patch.object(hl.time, "time", return_value=later):
            assert hl.take_retry()
        hl.recovered()
    # a restart doesn't refresh (and maybe log in) straight away: it waits for the next one on the schedule
    import investments.__main__ as inv
    saved = inv.LAST_HL
    with tempfile.TemporaryDirectory() as d:
        inv.LAST_HL = Path(d) / "last"
        assert inv.first_hl_due(10_000) == 0.0, "never refreshed: now"
        inv.LAST_HL.write_text("9000")
        assert inv.first_hl_due(10_000) == 9000 + inv.next_delay(), "refreshed recently: the next one on the schedule"
        inv.LAST_HL.write_text(str(10_000 - inv.next_delay() - 5))
        assert inv.first_hl_due(10_000) == 0.0, "overdue: now"
    inv.LAST_HL = saved
    # the keep-alive between refreshes only ever loads a page: it never logs in
    import inspect
    src = inspect.getsource(inv.watch)
    keep = src[src.index("between refreshes"):src.index("if (configured() and now >= due")]
    assert "logged_in()" in keep and "login(" not in keep.replace("logged_in(", "") and "refresh(" not in keep
    print("investments login safety OK")


if __name__ == "__main__":
    run()
