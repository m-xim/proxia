![proxia](docs/banner.png)

Shared free proxy pool with country/profile routing over HTTP API and a built-in `mihomo` gateway.

## Start

```bash
cat <<EOF > .env
PROXIA_API_TOKEN=$(openssl rand -hex 32)
PROXIA_GATEWAY_PASSWORD=$(openssl rand -hex 32)
PROXIA_COUNTRIES=RU
EOF
chmod 600 .env

docker compose up -d
```

## Use

### Gateway (HTTP + SOCKS5)

`mihomo` exposes a single mixed port (`7890`, HTTP + SOCKS5). The username selects the route: `<country>` (all live) or `<country>-<profile>` (`residential`, `mobile`, `datacenter`, `http`, `socks5`).

```bash
# Host loopback
curl -x http://ru:change-me@127.0.0.1:7890 https://ipv4.icanhazip.com
curl -x http://ru-residential:change-me@127.0.0.1:7890 https://ipv4.icanhazip.com
curl -x socks5h://ru-socks5:change-me@127.0.0.1:7890 https://ipv4.icanhazip.com

# From another container on the proxia-access network
curl -x http://ru:change-me@mihomo:7890 https://ipv4.icanhazip.com
```

### HTTP API

Interactive OpenAPI docs are at `http://127.0.0.1:8080/docs` (browser Basic Auth: any username, password is `PROXIA_API_TOKEN`).

```bash
# Fetch a single live-verified proxy
curl -H "Authorization: Bearer change-me" \
  "http://127.0.0.1:8080/v1/proxy?country=RU&profile=best"

# Fetch a Clash/Mihomo proxy-provider YAML
curl -H "Authorization: Bearer change-me" \
  "http://127.0.0.1:8080/v1/mihomo.yaml?country=RU&profile=residential"

# Import full FlClash / Clash Meta subscription by URL:
# https://<your-domain>/v1/clash.yaml?token=<PROXIA_API_TOKEN>
```

## Customize

- **Add countries**: set `PROXIA_COUNTRIES=RU,US,DE` in `.env` (usernames `ru`, `us`, `de`).
- **Add proxy sources**: pass comma-separated URLs in `.env`:
  ```env
  PROXIA_CHECKER_EXTRA_HTTP_URLS=https://example.com/http.txt
  PROXIA_CHECKER_EXTRA_SOCKS5_URLS=https://example.com/socks5.txt
  ```
  Built-in feeds are in [feeds.py](src/proxia/sources/feeds.py); custom adapters implement `ProxyAdapter` in [base.py](src/proxia/sources/base.py).
- **Expose gateway externally**: set `PROXIA_GATEWAY_BIND=0.0.0.0` in `.env` (defaults to `127.0.0.1`; restrict port `7890` in your firewall).
- **All settings**: see [docker-compose.yml](docker-compose.yml) and [settings.py](src/proxia/settings.py).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
