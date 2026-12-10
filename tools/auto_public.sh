#!/bin/zsh
# 发版日自动推公开（作者在自己的 Mac 上用 launchd 定时跑，不随安装包发布）。作者 2026-12-02 授权：设了自动以后，
# 每个发版日有比正式版新的内测版就直接转正发出去，不用再问。
# 什么都不发的情况：没有新内测、main 上有内测没测过的改动、测试没过、今天不是发版日——ship.py 自己会停。
# 结果弹一条 Mac 通知，详细日志在 ~/Library/Logs/changri-autopublic.log。
#
# 2026-12-10 改：在一份单独的主线代码里发（默认 ~/.changri-autopublic/repo，CHANGRI_AUTOPUBLIC_DIR 可改）。
# 起因：12-09 那次作者平时用的仓库停在别的项目的分支上，自动发版看到不在 main 就停了。
# 现在平时那份仓库在哪个分支、有没有没提交的东西都不影响；单独那份第一次跑时从平时那份复制出来，
# .venv 直接借平时那份的（tests/run.py 会把 PYTHONPATH 指到单独那份的 src，测的是单独那份的代码）。
# launchd 最好直接指向单独那份里的这个脚本（每次跑都先拉到最新 main，脚本本身也跟着更新）；
# 还指向平时那份的话也行：这里会转去单独那份，用 main 上最新的脚本跑。
set -u
LOG="$HOME/Library/Logs/changri-autopublic.log"
WORK="${CHANGRI_AUTOPUBLIC_DIR:-$HOME/.changri-autopublic/repo}"
export PATH="$HOME/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:$PATH"

note() { osascript -e "display notification \"$1\" with title \"长日bot 自动发版\"" >/dev/null 2>&1; echo "$(date '+%F %T') $1" >> "$LOG"; }

SELF_BOT="$(cd "$(dirname "$0")/.." && pwd)"
SELF_REPO="$(cd "$SELF_BOT/../.." && pwd)"

exec >> "$LOG" 2>&1

# ---- 第一段：还没在单独那份里 → 准备好单独那份，拉到最新 main，用它里面的脚本重新跑
if [ "${CHANGRI_AUTOPUBLIC_INNER:-}" != "1" ]; then
  echo "==== $(date '+%F %T') 开始"
  if [ "$SELF_REPO" != "$(cd "$WORK" 2>/dev/null && pwd)" ]; then
    MAIN_REPO="$SELF_REPO"          # 平时那份：借它的 .venv，第一次从它复制
  else
    MAIN_REPO=""
  fi
  if [ ! -d "$WORK/.git" ]; then
    if [ -z "$MAIN_REPO" ]; then note "单独的发版目录坏了，没发"; exit 1; fi
    mkdir -p "$(dirname "$WORK")"
    url="$(git -C "$MAIN_REPO" remote get-url origin)"
    if ! git clone -q "$MAIN_REPO" "$WORK" || ! git -C "$WORK" remote set-url origin "$url"; then
      rm -rf "$WORK"; note "准备单独的发版目录失败，没发"; exit 1
    fi
    echo "第一次：从 $MAIN_REPO 复制出单独的发版目录 $WORK"
  fi
  cd "$WORK" || { note "找不到单独的发版目录，没发"; exit 1; }
  if ! git fetch -q --tags origin main; then note "拉最新代码失败（可能没网），没发"; exit 1; fi
  if [ "$(git branch --show-current)" != "main" ]; then
    git checkout -q -B main origin/main && git branch -q --set-upstream-to=origin/main main
  fi
  # 上次发到一半停了留下的提交没推上去时，这里合不上就停，等人看
  if ! git pull -q --no-rebase --no-edit origin main; then note "单独的发版目录合不上最新代码，没发：看日志"; exit 1; fi
  BOT="$WORK/长日/长日bot"
  if [ ! -e "$BOT/.venv" ]; then
    if [ -n "$MAIN_REPO" ] && [ -x "$MAIN_REPO/长日/长日bot/.venv/bin/python" ]; then
      ln -s "$MAIN_REPO/长日/长日bot/.venv" "$BOT/.venv"
    else
      note "单独的发版目录里没有 Python 环境，没发：用平时那份仓库里的脚本跑一次就会接上"; exit 1
    fi
  fi
  CHANGRI_AUTOPUBLIC_INNER=1 exec /bin/zsh "$BOT/tools/auto_public.sh"
fi

# ---- 第二段：在单独那份的最新 main 上发
BOT="$SELF_BOT"
cd "$BOT" || { note "找不到发版目录，没发"; exit 1; }
if [ "$(git branch --show-current)" != "main" ]; then note "单独的发版目录不在 main 分支，没发"; exit 1; fi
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
