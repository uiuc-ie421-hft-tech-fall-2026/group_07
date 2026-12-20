"""Exercise the Grafana import API inside a disposable, disconnected container."""

import json
from pathlib import Path
import subprocess
import sys

SCRIPT = r"""
    cat > /tmp/import.json
    export GF_SECURITY_ADMIN_PASSWORD=$(cat /proc/sys/kernel/random/uuid)
    export GF_SERVER_HTTP_ADDR=127.0.0.1 GF_ANALYTICS_REPORTING_ENABLED=false
    export GF_PLUGINS_PREINSTALL_DISABLED=true GF_ANALYTICS_CHECK_FOR_UPDATES=false
    /run.sh >/tmp/grafana.log 2>&1 &
    api() {
        path=$1
        shift
        curl -fsS --max-time 8 -u "admin:$GF_SECURITY_ADMIN_PASSWORD" \
            -H "Content-Type: application/json" "http://127.0.0.1:3000/api/$path" "$@"
    }
    for i in $(seq 1 45); do
        if api health >/dev/null 2>&1; then break; fi
        sleep 1
    done
    api datasources -d "{\"name\":\"Fixture\",\"uid\":\"test-prom\",\"type\":\"prometheus\",\"access\":\"proxy\",\"url\":\"http://127.0.0.1:9090\"}" >/dev/null
    api dashboards/import --data-binary @/tmp/import.json >/dev/null
    api dashboards/uid/ie421-server-metrics
"""


def main():
    path = Path(__file__).with_name("server-metrics.json")
    payload = {"dashboard": json.loads(path.read_text(encoding="utf-8")),
               "inputs": [{"name": "DS_PROMETHEUS", "pluginId": "prometheus",
                           "type": "datasource", "value": "test-prom"}]}
    result = subprocess.run(["docker", "run", "--rm", "-i", "--network", "none",
                             "--entrypoint", "/bin/sh", "grafana/grafana:12.3.1", "-ec", SCRIPT],
                            input=json.dumps(payload), stdout=subprocess.PIPE, text=True, check=True)
    model = json.loads(result.stdout)["dashboard"]
    panels = model["panels"]
    objects = model["templating"]["list"] + panels + [q for p in panels for q in p["targets"]]
    if len(panels) != 8 or any(obj["datasource"]["uid"] != "test-prom" for obj in objects):
        sys.exit("Grafana did not import all panels and bind the selected data source")
    print("Grafana import passed with 8 panels and the selected Prometheus source")


if __name__ == "__main__":
    main()
