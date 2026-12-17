from tracegate import guard


def logs(n: int): return "error log\n" * n


with guard.session(conversation_id="demo", agent_name="log-reader") as g:
    safe_logs = g.wrap(logs, read_only=True, compact_over_bytes=1200)
    print([guard.attempt(safe_logs, n=n) for n in ("bad", "bad", 2000)], g.summary())
