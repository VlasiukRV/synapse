# /etc/nginx/conf.d/site_api_template.inc

# Only the public form API is exposed. The URI in proxy_pass makes nginx forward
# the normalized path, so "../" tricks cannot reach other endpoints.
location /api/v1/synapse/ {

            proxy_pass http://synapse:8000/api/v1/synapse/;
            proxy_set_header X-Client-ID $client_id;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
            proxy_set_header X-Forwarded-Proto $scheme;

            proxy_read_timeout 90;
            proxy_connect_timeout 90;
        }

# Everything else, including the admin API (/api/v1/sites), is not public.
location ^~ /api/ {
            return 404;
        }
