# kvm-hub

The hub's front door for agents and other PCs; see `docs/HUB-NETWORK.md` for the whole picture.

`hub.py serve` (as `kvm-hub.service`, on 127.0.0.1:8003 behind Caddy) serves:

- `/mcp`: the BMC tools from `services/kvm-mcp` over MCP streamable HTTP (JSON responses, no sessions),
  for agents on other machines. Each request needs `Authorization: Bearer <token>`; the token's access
  (read, control, full) caps the call on top of the server's own access, and tools above the cap are not
  listed. Calls above read are audited with `actor: token:<name>`.
- `/ca.crt`: Caddy's local root certificate, for trusting the hub from a new PC.
- `/hub/api/*`: the Hub page (`web/hub.html`). kvm-hub forwards the request's cookie to kvm-web's
  `/api/auth/me` to learn the user and role: operators can chat with the hub agent and approve its
  actions; admins also manage tokens and the agent's settings.

`agent.py` is the hub's own agent. Its model is Claude through the Anthropic API with the owner's key
(official `anthropic` SDK, installed into `/var/lib/kvm/hub-venv` by `install.sh`; defaults to
`claude-opus-5-5` with server-side refusal fallback), or any OpenAI-compatible endpoint given by address
(Ollama, llama.cpp, vLLM, LM Studio). Settings live in `/etc/kvm/agent.conf` (0600; the key is never
returned to the browser). Tool calls the `CONFIRM` policy covers pause the conversation until a person
approves or declines on the Hub page; the decision and the call are both audited. `WATCH_INTERVAL_MIN`
runs a read-only health check on a timer and records alerts in `/var/lib/kvm/agent/alerts.jsonl`.
Conversations are kept in memory (the last 40) and start empty after a restart.

```sh
sudo hub.py token add laptop --access control   # prints the token once, plus per-OS setup
sudo hub.py token list
sudo hub.py token rm laptop
sudo hub.py connect                             # addresses and setup without a token
```

Tests: `make test-hub-gateway` (fake X9, stub console sign-in, fake Anthropic client and a fake
OpenAI-compatible server) and `tests/hub_ui.test.cjs` in `make test-frontend`.
