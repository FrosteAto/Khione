#!/bin/sh
# Gluetun runs this, inside its own container, each time ProtonVPN's
# forwarded port comes up or goes down (VPN_PORT_FORWARDING_UP_COMMAND and
# _DOWN_COMMAND in docker-compose.yml), and it tells qBittorrent:
#
#   gluetun-port.sh up PORT INTERFACE
#   gluetun-port.sh down
#
# qBittorrent takes this without a login because it comes from localhost
# (WebUI\LocalHostAuth=false).
#
# DHT, which finds peers without a tracker, stops for good when
# qBittorrent's port changes: it sits at 0 nodes until it's switched off
# and on again. So "up" does that too, unless DHT is switched off already.
#
# Gluetun logs anything printed to stderr as an error.

api=http://127.0.0.1:8090/api/v2/app

tell() {
  wget -q -O /dev/null --retry-connrefused --post-data "json=$1" "$api/setPreferences" && return
  echo "qBittorrent didn't take: $1" >&2
  exit 1
}

case "$1" in
  up)
    case "$2" in
      '' | *[!0-9]*) echo "Not a port: $2" >&2; exit 1 ;;
    esac
    tell "{\"listen_port\":$2,\"current_network_interface\":\"$3\",\"random_port\":false,\"upnp\":false}"
    if wget -q -O - "$api/preferences" | grep -q '"dht": *true'; then
      tell '{"dht":false}'
      sleep 1
      tell '{"dht":true}'
    fi
    ;;
  down)
    # qBittorrent has to listen again after a reconnect, so stop it now.
    tell '{"listen_port":0,"current_network_interface":"lo"}'
    ;;
  *)
    echo "Usage: $0 up PORT INTERFACE | down" >&2
    exit 1
    ;;
esac
