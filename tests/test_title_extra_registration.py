"""Regression test: enriched title metadata must be reachable from the Flask app."""

def test_title_extra_blueprint_is_registered(monkeypatch):
    # app.py intentionally refuses to start without an API key.
    monkeypatch.setenv("API_KEY", "test-only-key")

    import app as netfly_app

    routes = {rule.rule for rule in netfly_app.app.url_map.iter_rules()}
    assert "/v2/title/<token>/extra" in routes
