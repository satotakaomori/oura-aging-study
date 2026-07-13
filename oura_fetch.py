#!/usr/bin/env python3
"""
oura_fetch.py — Oura Ring 4 データ取得ツール (API v2 / OAuth2)

個人アクセストークン(PAT)は2025年12月に廃止されたため、自分1人のデータでも
OAuth2 認可コードフローを使う。OuraはリダイレクトURIにlocalhostを許可するので、
このスクリプトだけでノートPC上で認可→トークン取得→データ取得まで完結する。

使い方:
  1) 環境変数に OAuth アプリの資格情報を入れる (cloud.ouraring.com で登録したもの)
       export OURA_CLIENT_ID=xxxxxxxx
       export OURA_CLIENT_SECRET=yyyyyyyy
     ※アプリ登録時の Redirect URI は http://localhost:8765/callback にしておく
  2) 初回だけ認可 (ブラウザが開く → 「許可」を押す):
       python oura_fetch.py auth
  3) データ取得 (過去90日を例に):
       python oura_fetch.py fetch --start 2026-04-03 --end 2026-07-02 --participant P01

出力:
  data_lake/oura/<participant>/<endpoint>_<start>_<end>.json   ← 生JSON(証跡)
  トークンは oura_tokens.json に保存 (自動リフレッシュ)。※Gitに commit しないこと
"""
import os, sys, json, time, argparse, http.server, urllib.parse, threading, webbrowser
from datetime import datetime, timezone

import requests

# ---- 定数 (2026-07 時点の API v2 仕様) ----
AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL     = "https://api.ouraring.com/oauth/token"
API_BASE      = "https://api.ouraring.com/v2/usercollection"
REDIRECT_URI  = "http://localhost:8765/callback"   # アプリ登録時と完全一致させる
REDIRECT_PORT = 8765
# 要求するスコープ(必要な分だけ)。ユーザーは個別に許可/拒否できる。
SCOPES = ["personal", "daily", "heartrate", "workout", "session", "spo2",
          "tag", "stress", "heart_health", "ring_configuration"]
TOKENS_FILE = "oura_tokens.json"

# 日付レンジ型 (start_date / end_date, YYYY-MM-DD)
DATE_ENDPOINTS = [
    "daily_sleep", "daily_activity", "daily_readiness", "daily_spo2",
    "daily_stress", "daily_cardiovascular_age", "daily_resilience",
    "sleep", "sleep_time", "daily_vo2max", "workout", "session", "tag",
    "enhanced_tag",
]
# datetimeレンジ型 (start_datetime / end_datetime, ISO8601)
DATETIME_ENDPOINTS = ["heartrate"]
# 単発ドキュメント (レンジ不要)
SINGLE_ENDPOINTS = ["personal_info", "ring_configuration"]


# ======================================================================
# 1) 認可 (初回のみ): ブラウザで許可 → code を localhost で受け取り → token 交換
# ======================================================================
class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    code = None
    def do_GET(self):
        q = urllib.parse.urlparse(self.path)
        if q.path == "/callback":
            params = urllib.parse.parse_qs(q.query)
            _CallbackHandler.code = params.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("認可が完了しました。この画面を閉じてターミナルに戻ってください。".encode("utf-8"))
        else:
            self.send_response(404); self.end_headers()
    def log_message(self, *a):  # サーバーログを抑制
        pass


def authorize():
    cid = os.environ["OURA_CLIENT_ID"]
    csec = os.environ["OURA_CLIENT_SECRET"]
    state = os.urandom(8).hex()
    params = {
        "response_type": "code",
        "client_id": cid,
        "redirect_uri": REDIRECT_URI,
        "scope": " ".join(SCOPES),
        "state": state,
    }
    url = AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)

    # localhost の受け皿サーバーを起動
    server = http.server.HTTPServer(("localhost", REDIRECT_PORT), _CallbackHandler)
    t = threading.Thread(target=server.handle_request)  # 1リクエストだけ捌く
    t.start()

    print("ブラウザで認可ページを開きます。表示された画面で『許可』を押してください。")
    print("開かない場合は以下を手動で開いてください:\n" + url)
    webbrowser.open(url)
    t.join(timeout=300)
    server.server_close()

    code = _CallbackHandler.code
    if not code:
        sys.exit("認可コードを取得できませんでした。Redirect URI がアプリ登録と一致しているか確認してください。")

    # code → access/refresh token
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": REDIRECT_URI,
        "client_id": cid,
        "client_secret": csec,
    }, timeout=30)
    resp.raise_for_status()
    tok = resp.json()
    tok["obtained_at"] = int(time.time())
    with open(TOKENS_FILE, "w") as f:
        json.dump(tok, f, indent=2)
    print(f"トークンを {TOKENS_FILE} に保存しました。有効期限 {tok.get('expires_in','?')} 秒。")
    print("以後は `python oura_fetch.py fetch ...` でデータ取得できます。")


def _load_tokens():
    if not os.path.exists(TOKENS_FILE):
        sys.exit("トークンがありません。先に `python oura_fetch.py auth` を実行してください。")
    with open(TOKENS_FILE) as f:
        return json.load(f)


def _valid_access_token():
    """期限切れ間近なら refresh_token で更新して返す。"""
    tok = _load_tokens()
    age = time.time() - tok.get("obtained_at", 0)
    if age < tok.get("expires_in", 86400) - 300:
        return tok["access_token"]
    # リフレッシュ
    cid = os.environ["OURA_CLIENT_ID"]; csec = os.environ["OURA_CLIENT_SECRET"]
    resp = requests.post(TOKEN_URL, data={
        "grant_type": "refresh_token",
        "refresh_token": tok["refresh_token"],
        "client_id": cid, "client_secret": csec,
    }, timeout=30)
    resp.raise_for_status()
    new = resp.json(); new["obtained_at"] = int(time.time())
    # refresh_token が返らない場合は旧値を維持
    new.setdefault("refresh_token", tok["refresh_token"])
    with open(TOKENS_FILE, "w") as f:
        json.dump(new, f, indent=2)
    print("アクセストークンをリフレッシュしました。")
    return new["access_token"]


# ======================================================================
# 2) データ取得: 全エンドポイントをページネーション込みで回収し生JSONを保存
# ======================================================================
def _get(endpoint, headers, params):
    """1エンドポイントを next_token を辿って全件取得し data のリストを返す。"""
    url = f"{API_BASE}/{endpoint}"
    rows = []
    while True:
        r = requests.get(url, headers=headers, params=params, timeout=60)
        if r.status_code == 429:            # レート制限 → 指数バックオフ
            wait = 30
            print(f"  429 rate limit。{wait}s 待機して再試行...")
            time.sleep(wait); continue
        if r.status_code == 403:
            print(f"  [skip] {endpoint}: 403 (スコープ未許可 or メンバーシップ未加入)")
            return rows
        r.raise_for_status()
        body = r.json()
        if "data" in body:                  # 複数ドキュメント型
            rows.extend(body["data"])
            nxt = body.get("next_token")
            if nxt:
                params = dict(params); params["next_token"] = nxt
                continue
        else:                               # 単発ドキュメント型
            rows.append(body)
        break
    return rows


def fetch(start, end, participant):
    token = _valid_access_token()
    headers = {"Authorization": f"Bearer {token}"}
    outdir = os.path.join("data_lake", "oura", participant)
    os.makedirs(outdir, exist_ok=True)

    start_dt = f"{start}T00:00:00+00:00"
    end_dt   = f"{end}T23:59:59+00:00"

    summary = {}
    def save(endpoint, rows):
        path = os.path.join(outdir, f"{endpoint}_{start}_{end}.json")
        with open(path, "w") as f:
            json.dump(rows, f, ensure_ascii=False, indent=1)
        summary[endpoint] = len(rows)
        print(f"  {endpoint:28s} {len(rows):5d} 件 → {path}")

    print(f"[{participant}] {start} 〜 {end} を取得します")
    for ep in SINGLE_ENDPOINTS:
        save(ep, _get(ep, headers, {}))
    for ep in DATE_ENDPOINTS:
        save(ep, _get(ep, headers, {"start_date": start, "end_date": end}))
    for ep in DATETIME_ENDPOINTS:
        save(ep, _get(ep, headers, {"start_datetime": start_dt, "end_datetime": end_dt}))

    # 取得サマリを記録
    meta = {"participant": participant, "start": start, "end": end,
            "fetched_at": datetime.now(timezone.utc).isoformat(), "counts": summary}
    with open(os.path.join(outdir, f"_manifest_{start}_{end}.json"), "w") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"完了。合計エンドポイント {len(summary)}、心拍 {summary.get('heartrate',0)} 点。")


# ======================================================================
def main():
    ap = argparse.ArgumentParser(description="Oura API v2 データ取得")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth", help="初回認可 (ブラウザで許可)")
    fp = sub.add_parser("fetch", help="データ取得")
    fp.add_argument("--start", required=True, help="開始日 YYYY-MM-DD")
    fp.add_argument("--end", required=True, help="終了日 YYYY-MM-DD")
    fp.add_argument("--participant", default="P01", help="仮名ID (既定 P01)")
    args = ap.parse_args()

    if args.cmd == "auth":
        authorize()
    elif args.cmd == "fetch":
        fetch(args.start, args.end, args.participant)


if __name__ == "__main__":
    main()
