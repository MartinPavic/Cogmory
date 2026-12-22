from app.worker import celery_app, ping


def test_ping_task(monkeypatch):
    monkeypatch.setitem(celery_app.conf, "task_always_eager", True)
    assert ping.delay().get() == "pong"
