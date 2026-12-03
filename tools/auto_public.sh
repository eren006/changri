#!/bin/zsh
# 发版日自动推公开（作者在自己的 Mac 上用 launchd 定时跑，不随安装包发布）。作者 2026-12-02 授权：设了自动以后，
# 每个发版日有比正式版新的内测版就直接转正发出去，不用再问。
# 什么都不发的情况：没有新内测、main 上有内测没测过的改动、测试没过、今天不是发版日——ship.py 自己会停。
# 结果弹一条 Mac 通知，详细日志在 ~/Library/Logs/changri-autopublic.log。
set -u
BOT="$(cd "$(dirname "$0")/.." && pwd)"
REPO="$(cd "$BOT/../.." && pwd)"
LOG="$HOME/Library/Logs/changri-autopublic.log"
STASH="$(mktemp -d)"
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

note() { osascript -e "display notification \"$1\" with title \"长日bot 自动发版\"" >/dev/null 2>&1; echo "$(date '+%F %T') $1" >> "$LOG"; }

restore() {
  [ -f "$STASH/.env" ] && mv "$STASH/.env" "$BOT/.env"
  [ -f "$STASH/hook.cache.json" ] && mkdir -p "$BOT/.impeccable" && mv "$STASH/hook.cache.json" "$BOT/.impeccable/"
  rmdir "$STASH" 2>/dev/null
}
trap restore EXIT

exec >> "$LOG" 2>&1
echo "==== $(date '+%F %T') 开始"
cd "$REPO" || { note "找不到仓库，没发"; exit 1; }
if [ "$(git branch --show-current)" != "main" ]; then note "电脑上的仓库不在 main 分支，没发"; exit 1; fi
if ! git pull -q --no-rebase --no-edit origin main; then note "拉最新代码失败（可能没网或有冲突），没发"; exit 1; fi
# 本机老配置文件会让测试挂、设计工具缓存会被当成没提交的改动：发版时先挪开，结束放回
[ -f "$BOT/.env" ] && mv "$BOT/.env" "$STASH/.env"
[ -f "$BOT/.impeccable/hook.cache.json" ] && mv "$BOT/.impeccable/hook.cache.json" "$STASH/"
cd "$BOT"
# caffeinate：跑的时候不让 Mac 睡（2026-12-02 第一次自动发版，测试跑到一半 Mac 睡着，拖了一个半小时还连不上临时数据库）
out="$(caffeinate -i .venv/bin/python -u tools/ship.py --public --yes 2>&1)"; rc=$?
echo "$out"
if [ $rc -eq 0 ]; then
  ver="$(echo "$out" | grep -o '^[0-9.]* 发完了' | head -1 | cut -d' ' -f1)"
  note "已发布 ${ver:-新版本}"
elif echo "$out" | grep -q "内测没有比正式版新的版本"; then
  note "今天没有新的内测版，没发"
elif echo "$out" | grep -q "内测没测过"; then
  note "main 上有内测没测过的改动，没发：先发一个新内测"
elif echo "$out" | grep -q "今天不能发"; then
  note "今天不是发版日，没发"
else
  note "发版停在半路了，看日志 ~/Library/Logs/changri-autopublic.log"
fi
exit $rc
