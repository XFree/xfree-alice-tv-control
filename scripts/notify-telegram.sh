#!/usr/bin/env bash
# Отправка форматированного уведомления о результате CI/Release в Telegram.
# Использование:
#   TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... NOTIFY_STATUS=success bash scripts/notify-telegram.sh
#   NOTIFY_DRY_RUN=1 NOTIFY_STATUS=success bash scripts/notify-telegram.sh
set -euo pipefail

BOT_TOKEN="${TELEGRAM_BOT_TOKEN:-}"
CHAT_ID="${TELEGRAM_CHAT_ID:-}"
DRY_RUN="${NOTIFY_DRY_RUN:-0}"

if [[ "$DRY_RUN" != "1" ]] && [[ -z "$BOT_TOKEN" || -z "$CHAT_ID" ]]; then
  echo "[!] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set; skipping Telegram notification"
  exit 0
fi

STATUS="${NOTIFY_STATUS:-${JOB_STATUS:-success}}"
WORKFLOW="${NOTIFY_WORKFLOW:-${GITHUB_WORKFLOW:-CI}}"
JOB_NAME="${NOTIFY_JOB:-${GITHUB_JOB:-}}"
REPO="${NOTIFY_REPO:-${GITHUB_REPOSITORY:-xfree-ha}}"
REF_NAME="${NOTIFY_REF:-${GITHUB_REF_NAME:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)}}"
SHA_FULL="${NOTIFY_SHA:-${GITHUB_SHA:-$(git rev-parse HEAD 2>/dev/null || echo '')}}"
SHA_SHORT="${SHA_FULL:0:7}"
ACTOR="${NOTIFY_ACTOR:-${GITHUB_ACTOR:-}}"
EVENT="${NOTIFY_EVENT:-${GITHUB_EVENT_NAME:-}}"
RUN_ID="${NOTIFY_RUN_ID:-${GITHUB_RUN_ID:-}}"
RUN_NUMBER="${NOTIFY_RUN_NUMBER:-${GITHUB_RUN_NUMBER:-}}"
SERVER_URL="${NOTIFY_SERVER_URL:-${GITHUB_SERVER_URL:-https://github.com}}"
DETAILS="${NOTIFY_DETAILS:-}"

COMMIT_MSG=""
if command -v git >/dev/null 2>&1 && git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  COMMIT_MSG="$(git log -1 --pretty=%s 2>/dev/null || true)"
fi

APP_VERSION="${NOTIFY_VERSION:-}"
if [[ -z "$APP_VERSION" && -f VERSION ]]; then
  APP_VERSION="$(tr -d '[:space:]' < VERSION || true)"
fi
if [[ -z "$APP_VERSION" ]]; then
  APP_VERSION="$(python3 - <<'PY' 2>/dev/null || true
import glob, json
for path in sorted(glob.glob("custom_components/*/manifest.json")):
    with open(path, "r", encoding="utf-8") as fh:
        print(json.load(fh).get("version", ""))
        break
PY
)"
fi

export BOT_TOKEN CHAT_ID DRY_RUN STATUS WORKFLOW JOB_NAME REPO REF_NAME \
       SHA_FULL SHA_SHORT ACTOR EVENT RUN_ID RUN_NUMBER SERVER_URL DETAILS \
       COMMIT_MSG APP_VERSION NOTIFY_TITLE NOTIFY_ACTION_LABEL NOTIFY_ACTION_URL

python3 - <<'PY'
import html
import json
import os
import sys
import urllib.error
import urllib.request

status = (os.environ.get("STATUS") or "unknown").lower()
workflow = os.environ.get("WORKFLOW", "CI")
wf_low = workflow.lower()

if "release" in wf_low:
    kind_icon, kind_name = "🚀", "РЕЛИЗ"
else:
    kind_icon, kind_name = "⚙️", "CI ПАЙПЛАЙН"

if status == "success":
    icon, state_label = "✅", f"{kind_name} ПРОЙДЕН"
elif status == "started":
    icon, state_label = "⏳", f"{kind_name} ЗАПУЩЕН"
elif status == "failure":
    icon, state_label = "❌", f"{kind_name} УПАЛ"
elif status == "cancelled":
    icon, state_label = "⚠️", f"{kind_name} ОТМЕНЁН"
else:
    icon, state_label = "ℹ️", f"{kind_name}: {status.upper()}"

repo = os.environ.get("REPO", "xfree-ha")
repo_short = repo.split("/")[-1]
job_name = os.environ.get("JOB_NAME", "")
ref_name = os.environ.get("REF_NAME", "unknown")
sha_full = os.environ.get("SHA_FULL", "")
sha_short = os.environ.get("SHA_SHORT", "")
commit_msg = os.environ.get("COMMIT_MSG", "")
actor = os.environ.get("ACTOR", "")
event = os.environ.get("EVENT", "")
run_id = os.environ.get("RUN_ID", "")
run_num = os.environ.get("RUN_NUMBER", "")
server_url = os.environ.get("SERVER_URL", "").rstrip("/")
details = os.environ.get("DETAILS", "")
app_version = os.environ.get("APP_VERSION", "")

run_url = ""
commit_url = ""
if server_url and repo:
    run_url = f"{server_url}/{repo}/actions/runs/{run_id}" if run_id else f"{server_url}/{repo}/actions"
    if sha_full or sha_short:
        commit_url = f"{server_url}/{repo}/commit/{sha_full or sha_short}"

header_title = os.environ.get("NOTIFY_TITLE", "").strip() or state_label
lines = [f"{icon} <b>{html.escape(header_title)}</b> · <code>{html.escape(repo_short)}</code>"]
stage = f"{kind_icon} <code>{html.escape(workflow)}</code>"
if job_name and job_name.lower() != wf_low:
    stage += f" › <code>{html.escape(job_name)}</code>"
lines.append(stage)

card = [f"🌿 <b>Ветка / тег:</b> <code>{html.escape(ref_name)}</code>"]
if app_version:
    card.append(f"📦 <b>Версия:</b> <code>{html.escape(app_version)}</code>")
if sha_short:
    sha_part = (
        f'<a href="{html.escape(commit_url, quote=True)}"><code>{html.escape(sha_short)}</code></a>'
        if commit_url else f"<code>{html.escape(sha_short)}</code>"
    )
    card.append(f"🔖 <b>Коммит:</b> {sha_part}")
if commit_msg:
    if len(commit_msg) > 90:
        commit_msg = commit_msg[:87] + "..."
    card.append(f"💬 <i>{html.escape(commit_msg)}</i>")
if actor or event:
    meta = [f"<code>{html.escape(p)}</code>" for p in (actor, event) if p]
    card.append(f"👤 <b>Запуск:</b> {' · '.join(meta)}")
lines.append("<blockquote>" + "\n".join(card) + "</blockquote>")

if details:
    lines.append(f"📌 <b>Детали:</b> {html.escape(details)}")

keyboard = []
nav_row = []
if run_url:
    run_lbl = f"📊 Run #{run_num or run_id}" if (run_num or run_id) else "📊 Actions"
    nav_row.append({"text": run_lbl, "url": run_url})
if commit_url and sha_short:
    nav_row.append({"text": f"🔍 {sha_short}", "url": commit_url})
if nav_row:
    keyboard.append(nav_row)

act_label = os.environ.get("NOTIFY_ACTION_LABEL", "").strip()
act_url = os.environ.get("NOTIFY_ACTION_URL", "").strip()
if act_label and act_url:
    keyboard.append([{"text": act_label, "url": act_url}])

payload_dict = {
    "chat_id": os.environ.get("CHAT_ID", ""),
    "text": "\n".join(lines),
    "parse_mode": "HTML",
    "disable_web_page_preview": True,
}
if keyboard:
    payload_dict["reply_markup"] = {"inline_keyboard": keyboard}

if os.environ.get("DRY_RUN") == "1":
    print(payload_dict["text"])
    if keyboard:
        print("[buttons]", json.dumps(keyboard, ensure_ascii=False))
    sys.exit(0)

url = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/sendMessage"
req = urllib.request.Request(
    url,
    data=json.dumps(payload_dict).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
        if not data.get("ok"):
            print(f"[!] Telegram API error: {data}", file=sys.stderr)
            sys.exit(1)
        print("[ok] Telegram notification sent")
except urllib.error.HTTPError as exc:
    print(f"[!] Telegram HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')}", file=sys.stderr)
    sys.exit(1)
except Exception as exc:
    print(f"[!] Telegram notify failed: {exc}", file=sys.stderr)
    sys.exit(1)
PY
