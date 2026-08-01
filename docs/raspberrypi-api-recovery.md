# Raspberry Pi API recovery

MiLumo's LAN API normally runs at `http://raspberrypi.local:8081`.
`raspberry.local` is not the configured hostname.

## Distinguish network failure from authentication

```bash
curl -i http://raspberrypi.local:8081/health
curl -i http://raspberrypi.local:8081/management/access
```

`/health` should return `200` without a token. A protected endpoint returning
`401` means the API is reachable and needs a bearer token. `ERR_CONNECTION_REFUSED`
means no process is accepting connections on port 8081; it is not fixed by
entering a token.

If `.local` discovery fails, find the Pi's current LAN IP in the router or
use a local console, then replace the hostname in the commands:

```bash
curl -i http://PI_LAN_IP:8081/health
```

## Repair the service on the Pi

From the Pi's console or an already-authorized SSH session:

```bash
sudo systemctl status milumohomekit --no-pager
sudo ss -ltnp | grep ':8081'
sudo journalctl -u milumohomekit -n 80 --no-pager
sudo systemctl restart milumohomekit
```

If the service is active but `ss` shows only `127.0.0.1:8081`, ensure
`config/milumo.env` contains:

```text
MILUMO_API_HOST=0.0.0.0
```

Then restart the service. The systemd unit loads this file before starting
`main.py --api-port 8081`.

## Generate the three tokens

When the tokens are missing, run this on the Pi—not in source control:

```bash
cd ~/MiLumoHomeKit
./create_role_tokens.sh
```

The script creates an administrator token, an operator token, and an
automation token for scripts. Store each value immediately in the appropriate
password manager/app. Existing tokens are preserved unless `ROTATE` is
explicitly entered. Rotation invalidates old app and script credentials.
