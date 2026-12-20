#!/usr/bin/env bash
# 给长日bot 装 Caddy（一键 HTTPS 用）。用法：sudo bash install_caddy.sh
# 做的事：装 Caddy（2.10 以上）→ 注册成开机自启的「接口模式」服务（只在本机 127.0.0.1:2019 收配置）→ 本机防火墙放行端口。
# 之后在设置平台的「HTTPS」页点「开通」，配置由程序推给 Caddy，不用再碰命令行。重复运行是安全的。
set -eu
[ "$(id -u)" -eq 0 ] || { echo "请用 sudo 运行：sudo bash $0"; exit 1; }
command -v systemctl >/dev/null 2>&1 || { echo "这台机器没有 systemd，暂不支持一键 HTTPS。"; exit 1; }
MIN="2.10.0"
UNIT=changri-caddy

ver() { caddy version 2>/dev/null | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+' | head -1 | tr -d v; }
ver_ok() { local v; v="$(ver)"; [ -n "$v" ] && [ "$(printf '%s\n%s\n' "$MIN" "$v" | sort -V | head -1)" = "$MIN" ]; }

# 已经有人用 Caddyfile 跑着自己的网站：不接管，免得弄坏它
if systemctl is-active --quiet caddy 2>/dev/null && [ -f /etc/caddy/Caddyfile ]; then
  if grep -vE '^\s*(#.*)?$' /etc/caddy/Caddyfile | grep -qvE '^\s*(:80 \{|root \* /usr/share/caddy|file_server|\})\s*$'; then
    echo "这台服务器上的 Caddy 已经在跑你自己的网站（/etc/caddy/Caddyfile），为了不弄坏它，脚本不接管。"
    echo "如果你确定要让长日bot 接管，先自己停掉它：sudo systemctl disable --now caddy，再重新运行这个脚本。"
    exit 1
  fi
fi

install_apt() {
  command -v apt-get >/dev/null 2>&1 || return 1
  echo "从 Caddy 官方软件源安装……"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y >/dev/null
  apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg >/dev/null
  curl -1sLf --max-time 30 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf --max-time 30 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' -o /etc/apt/sources.list.d/caddy-stable.list
  chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -y >/dev/null
  apt-get install -y caddy >/dev/null
}

# 先走作者的服务器，再走国内镜像，最后 GitHub：国内直连官网和 GitHub 只有十几 KB/s（2026-12-01 实测），要几十分钟。
# 从哪下都核对 Caddy 官方公布的 SHA-256，对不上就不装。换版本时：版本号、两个校验值（install_caddy.ps1 里也有）一起改，文件先放到作者的服务器上。
WANT="2.11.9"
SHA_amd64=5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb
SHA_arm64=5e377cff994fc9362a6fcf695c53f226cfca3a3ef85bd3a3687cf252d6310165
SOURCES="https://system.changri.work/caddy/$WANT https://gh-proxy.com/https://github.com/caddyserver/caddy/releases/download/v$WANT https://github.com/caddyserver/caddy/releases/download/v$WANT"

fetch_caddy() {          # $1 = 架构，$2 = 存到哪；连着 20 秒不到 40 KB/s 就换下一个地方（最后一个地方不管多慢都等）
  local file="caddy_${WANT}_linux_$1.tar.gz" sha base n=0 slow
  case "$1" in amd64) sha=$SHA_amd64 ;; arm64) sha=$SHA_arm64 ;; esac
  for base in $SOURCES; do
    n=$((n + 1)); slow="--speed-limit 40960 --speed-time 20"
    [ "$n" -lt 3 ] || slow="--speed-limit 1 --speed-time 60"
    case "$n" in 1) echo "下载 Caddy（18 MB，从作者的服务器）……" ;; 2) echo "下载 Caddy（18 MB，从国内镜像）……" ;; *) echo "下载 Caddy（18 MB，从 GitHub）……" ;; esac
    # shellcheck disable=SC2086
    if ! curl -fL --progress-bar --connect-timeout 15 $slow -o "$2" "$base/$file"; then echo "  没下成，换一个地方。"; continue; fi
    if echo "$sha  $2" | sha256sum -c - >/dev/null 2>&1; then return 0; fi
    echo "  文件不对，不用这一份。"
  done
  return 1
}

install_bin() {
  local arch tmp
  case "$(uname -m)" in
    x86_64|amd64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) echo "不认识的 CPU 架构 $(uname -m)"; return 1 ;;
  esac
  command -v curl >/dev/null 2>&1 || { apt-get install -y curl >/dev/null 2>&1 || yum install -y curl >/dev/null 2>&1 || true; }
  tmp="$(mktemp -d)"
  if ! fetch_caddy "$arch" "$tmp/c.tgz"; then echo "三个地方都没能下载到 Caddy。"; rm -rf "$tmp"; return 1; fi
  tar -xzf "$tmp/c.tgz" -C "$tmp" caddy || { rm -rf "$tmp"; return 1; }
  chmod 755 "$tmp/caddy"
  "$tmp/caddy" version >/dev/null 2>&1 || { echo "下载的文件不能运行。"; rm -rf "$tmp"; return 1; }
  install -m 755 "$tmp/caddy" /usr/bin/caddy
  rm -rf "$tmp"
}

# 软件包装的旧 Caddy：用软件包升级（直接盖文件会被下次升级冲掉）；没装过的直接下载
from_apt() { dpkg -s caddy >/dev/null 2>&1; }

if ver_ok; then
  echo "已经装了 Caddy $(ver)。"
else
  if from_apt; then install_apt || true; fi
  ver_ok || install_bin || true
  ver_ok || install_apt || true
  ver_ok || { echo "没能装上 2.10 以上的 Caddy，看看这台服务器能不能上网，过一会儿再运行一次。"; exit 1; }
  echo "已装好 Caddy $(ver)。"
fi

id caddy >/dev/null 2>&1 || useradd --system --home /var/lib/caddy --create-home --shell /usr/sbin/nologin caddy 2>/dev/null \
  || useradd --system --home /var/lib/caddy --create-home --shell /sbin/nologin caddy
mkdir -p /var/lib/caddy && chown caddy:caddy /var/lib/caddy

# 软件包自带的 caddy 服务跑的是默认欢迎页（占 80 端口和 2019 接口），换成我们的接口模式服务
if systemctl list-unit-files caddy.service >/dev/null 2>&1; then systemctl disable --now caddy >/dev/null 2>&1 || true; fi
if systemctl list-unit-files caddy-api.service >/dev/null 2>&1; then systemctl disable --now caddy-api >/dev/null 2>&1 || true; fi

cat > /etc/systemd/system/$UNIT.service <<'UNIT'
[Unit]
Description=Caddy（长日bot 的 HTTPS，配置由设置平台通过本机接口下发）
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
User=caddy
Group=caddy
Environment=HOME=/var/lib/caddy
ExecStart=/usr/bin/caddy run --environ --resume
TimeoutStopSec=5s
LimitNOFILE=1048576
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable --now $UNIT >/dev/null
systemctl restart $UNIT
sleep 2
if ! curl -fs --max-time 5 http://127.0.0.1:2019/config/ >/dev/null; then
  echo "Caddy 没有正常启动，查看日志：journalctl -u $UNIT -n 50"; exit 1
fi

# 本机防火墙：80 和 443（证书验证，有一个能通就行）、5443（设置平台 https）、6092-6199（各机器人小手机的 https）
if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw allow 5443/tcp >/dev/null; ufw allow 6092:6199/tcp >/dev/null
  echo "已在本机防火墙(ufw)放行 80、443、5443、6092-6199。"
fi
if command -v firewall-cmd >/dev/null && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port=80/tcp --add-port=443/tcp --add-port=5443/tcp --add-port=6092-6199/tcp >/dev/null && firewall-cmd --reload >/dev/null
  echo "已在本机防火墙(firewalld)放行 80、443、5443、6092-6199。"
fi

echo
echo "Caddy 已就绪。回到设置平台的「HTTPS」页刷新，点「开通 HTTPS」。"
echo "别忘了到云服务商的安全组放行 80、443 和 5443（以及小手机的 https 端口，页面上会列出来）。"
echo "80 和 443 被 nginx 占着也能用：页面上会给出让 nginx 转发的几行配置。"
echo "Caddy 的日志：journalctl -u $UNIT -f"
