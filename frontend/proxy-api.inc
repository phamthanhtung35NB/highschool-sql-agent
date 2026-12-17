# Shared by every /api location in nginx.conf.
proxy_set_header Host $host;
proxy_set_header X-Forwarded-For $client_ip;
proxy_set_header X-Forwarded-Proto $scheme;
# A CPU-hosted model can take over a minute; the browser gives up at 180 s.
proxy_read_timeout 300s;
proxy_send_timeout 300s;
