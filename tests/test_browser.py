import subprocess

from erp_agent.desktop.browser import Browser

HOST = "host.docker.internal"
TREE = f'''
  Root window id: 0x3d1 (the root window) (has no name)
     0x1a00003 "Login @ 23.0.1": ("{HOST}" "Google-chrome")  1280x800+0+0  +0+0
'''


def completed(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def browser_answering(*answers: subprocess.CompletedProcess) -> tuple[Browser, list[tuple]]:
    """A Browser whose docker exec calls return the given results in order; also returns the calls."""
    browser = Browser(container="sandbox-test")
    calls = []
    replies = iter(answers)

    def fake_exec(*args, check=True, detach=False):
        calls.append((args, check))
        return next(replies)

    browser._exec = fake_exec
    return browser, calls


def test_loaded_window_finds_the_page_window():
    browser, _ = browser_answering(completed(0, TREE))
    assert browser._loaded_window(HOST) == 0x1A00003


def test_loaded_window_ignores_a_window_still_titled_with_the_url():
    browser, _ = browser_answering(completed(0, TREE.replace("Login @ 23.0.1", f"{HOST}/")))
    assert browser._loaded_window(HOST) is None


def test_loaded_window_treats_a_vanished_window_as_not_loaded():
    # xwininfo fails when a window disappears during the query (Chrome starting up).
    bad_window = completed(1, stderr="X Error: BadWindow\nxwininfo: error: Can't query window tree")
    browser, calls = browser_answering(bad_window, completed(0, TREE))
    assert browser._loaded_window(HOST) is None
    assert browser._loaded_window(HOST) == 0x1A00003
    assert all(not check for _, check in calls)
