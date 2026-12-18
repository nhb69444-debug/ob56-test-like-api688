# zexxyh4x Free Fire Like API — OB56 (Final: Timing matched, structure unchanged)
# Author: zexxyh4x

from flask import Flask, request, jsonify
import asyncio, os, sys, json, binascii, logging, warnings, urllib.parse
import requests, aiohttp
from datetime import datetime, timedelta, timezone

try:
    import jwt
except Exception:
    jwt = None

warnings.filterwarnings("ignore")
try:
    import urllib3
    urllib3.disable_warnings()
except Exception:
    pass

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from google.protobuf.json_format import MessageToJson

import like_pb2
import like_count_pb2
import uid_generator_pb2

RELEASE_VERSION = "OB56"
HOST = "0.0.0.0"
PORT = int(os.getenv("PORT", "5000"))

TOKEN_CACHE = {}
TOKEN_LOCKS = {}
JWT_API_URL = os.getenv("JWT_API_URL", "https://zexxy-jwt-api.vercel.app/token")

# Timing matched to reference Smart Like System
JWT_TIMEOUT = 24
SEND_TIMEOUT = 5
FETCH_TIMEOUT = 10
BLAST_CONCURRENCY = 25
BLAST_TOTAL = 80
BLAST_BATCH = 25
BLAST_DELAY = 0.0


class _Fmt(logging.Formatter):
    ICONS = {"DEBUG": "·", "INFO": "›", "WARNING": "!", "ERROR": "×", "CRITICAL": "×"}

    def format(self, r):
        icon = self.ICONS.get(r.levelname, "·")
        msg = r.getMessage()
        if " | " in msg:
            tag, body = msg.split(" | ", 1)
            tag = tag.strip().upper()[:6].ljust(6)
        else:
            tag, body = r.levelname[:6].ljust(6), msg
        line = f"{icon} {self.formatTime(r, '%H:%M:%S')} ┃ {tag} ┃ {body}"
        if r.exc_info:
            line += "\n" + self.formatException(r.exc_info)
        return line


log = logging.getLogger("zexxy")
log.setLevel(logging.INFO)
log.handlers.clear()
_h = logging.StreamHandler(sys.stdout)
_h.setFormatter(_Fmt())
log.addHandler(_h)
log.propagate = False
logging.getLogger("werkzeug").setLevel(logging.ERROR)

app = Flask(__name__)
app.json.sort_keys = False


# ── zexxyh4x VAULT — obfuscated AES key + IV ────────────────────────────────
_ZZX_SEED = "zexxyh4x"
_ZZX_KEY_BLOB = bytes.fromhex("014234a3b1f193f681a9be2621187b68")
_ZZX_IV_BLOB = bytes.fromhex("410e60addfd99bfdc1b5d63217413f22")


def _keystream(seed, n):
    s = sum(ord(c) for c in seed) & 0xFFFFFFFF
    out = bytearray()
    for _ in range(n):
        s = (s * 31 + 17) & 0xFF
        out.append(s)
    return bytes(out)


def _unlock(blob, seed=_ZZX_SEED):
    ks = _keystream(seed, len(blob))
    return bytes(a ^ b for a, b in zip(blob, ks))


_KEY = _unlock(_ZZX_KEY_BLOB)
_IV = _unlock(_ZZX_IV_BLOB)
assert len(_KEY) == 16 and len(_IV) == 16, "zexxyh4x vault: unlock failed"


def zexxyh4x_encrypt(data):
    c = AES.new(_KEY, AES.MODE_CBC, _IV)
    return binascii.hexlify(c.encrypt(pad(data, AES.block_size))).decode()


aes_encrypt = zexxyh4x_encrypt


def get_client_url(region):
    if region == "IND":
        return "https://clientbp.freefireind.in"
    if region in ("BR", "US", "SAC", "NA"):
        return "https://client.us.freefiremobile.com"
    return "https://clientbp.ppmainecoonghj.com"


def _account_file(region):
    if region == "IND":
        return "account_ind.txt"
    if region in ("BR", "US", "SAC", "NA"):
        return "account_br.txt"
    return "account_bd.txt"


def _token_file(region):
    if region == "IND":
        return "token_ind.json"
    if region in ("BR", "US", "SAC", "NA"):
        return "token_br.json"
    return "token_bd.json"


def load_accounts(region):
    filename = _account_file(region)
    if not os.path.exists(filename):
        return []
    accounts = []
    try:
        with open(filename, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or ":" not in line:
                    continue
                uid, password = line.split(":", 1)
                uid, password = uid.strip(), password.strip()
                if uid and password:
                    accounts.append({"uid": uid, "password": password})
        return accounts
    except Exception as e:
        log.error(f"ACCTS | region={region} error={e}")
        return []


def load_fallback_tokens(region):
    filename = _token_file(region)
    if not os.path.exists(filename):
        return []
    try:
        with open(filename, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict) and x.get("token")]
    except Exception as e:
        log.warning(f"TOKENS| fallback {filename} error={e}")
    return []


def _get_lock(uid: str) -> asyncio.Lock:
    lock = TOKEN_LOCKS.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        TOKEN_LOCKS[uid] = lock
    return lock


async def generate_jwt_token(session: aiohttp.ClientSession, uid: str, password: str):
    try:
        encoded_password = urllib.parse.quote(password, safe="")
        url = f"{JWT_API_URL}?uid={uid}&password={encoded_password}"
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=JWT_TIMEOUT)) as response:
            if response.status == 200:
                data = await response.json(content_type=None)
                if isinstance(data, dict):
                    return data.get("jwt_token") or data.get("token")
        return None
    except Exception as e:
        log.warning(f"JWT   | uid={uid} error={e}")
        return None


def _parse_exp_utc(token: str, now: datetime) -> datetime:
    if jwt is not None:
        try:
            payload = jwt.decode(token, options={"verify_signature": False})
            exp = payload.get("exp")
            if isinstance(exp, (int, float)) and exp > now.timestamp():
                return datetime.fromtimestamp(exp, tz=timezone.utc)
        except Exception:
            pass
    return now + timedelta(hours=24)


async def get_valid_token(session: aiohttp.ClientSession, uid: str, password: str):
    lock = _get_lock(uid)
    async with lock:
        now = datetime.now(timezone.utc)
        cached = TOKEN_CACHE.get(uid)
        if cached and (cached["expires_at"] - now).total_seconds() > 1800:
            return cached["token"]

        token = await generate_jwt_token(session, uid, password)
        if not token:
            return None

        TOKEN_CACHE[uid] = {
            "token": token,
            "expires_at": _parse_exp_utc(token, now),
        }
        return token


def build_like_payload(uid: int, region: str):
    m = like_pb2.like()
    m.uid = uid
    m.region = region
    return m.SerializeToString()


def build_uid_payload(uid: int):
    m = uid_generator_pb2.uid_generator()
    m.saturn_ = uid
    m.garena = 1
    return m.SerializeToString()


def enc_uid(uid: int):
    try:
        return zexxyh4x_encrypt(build_uid_payload(uid))
    except Exception as e:
        log.error(f"ENC   | uid={uid} error={e}")
        return None


def decode_protobuf(data: bytes):
    if not data:
        return None
    try:
        info = like_count_pb2.Info()
        info.ParseFromString(data)
        return info
    except Exception as e:
        log.error(f"PROTO | error={e}")
        return None


def _headers(token: str):
    return {
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Expect": "100-continue",
        "X-Unity-Version": "2018.4.11f1",
        "X-GA": "v1 1",
        "ReleaseVersion": RELEASE_VERSION,
    }


def fetch_player(enc_uid_hex: str, region: str, token: str):
    url = get_client_url(region) + "/GetPlayerPersonalShow"
    try:
        r = requests.post(
            url,
            data=bytes.fromhex(enc_uid_hex),
            headers=_headers(token),
            verify=False,
            timeout=FETCH_TIMEOUT,
        )
        return decode_protobuf(r.content)
    except Exception as e:
        log.error(f"FETCH | region={region} error={e}")
        return None


async def send_like(session: aiohttp.ClientSession, enc_like_bytes: bytes, token: str, url: str):
    try:
        async with session.post(
            url,
            data=enc_like_bytes,
            headers=_headers(token),
            timeout=aiohttp.ClientTimeout(total=SEND_TIMEOUT),
            ssl=False,
        ) as r:
            return r.status
    except Exception as e:
        log.error(f"SEND  | error={e}")
        return None


async def _resolve_tokens(accounts: list, fallback_tokens: list, limit_first=None):
    if accounts:
        subset = accounts if limit_first is None else accounts[:limit_first]
        connector = aiohttp.TCPConnector(limit=BLAST_CONCURRENCY, ssl=False)
        resolved = []
        async with aiohttp.ClientSession(connector=connector) as session:
            for acc in subset:
                tok = await get_valid_token(session, acc["uid"], acc["password"])
                if tok:
                    resolved.append(tok)
        if resolved:
            return resolved
    return [x["token"] for x in fallback_tokens]


async def blast_likes(
    uid: int,
    region: str,
    url: str,
    accounts: list,
    fallback_tokens: list,
    total=BLAST_TOTAL,
    batch=BLAST_BATCH,
    delay=BLAST_DELAY,
):
    enc_like_bytes = AES.new(_KEY, AES.MODE_CBC, _IV).encrypt(
        pad(build_like_payload(uid, region), AES.block_size)
    )
    tokens = await _resolve_tokens(accounts, fallback_tokens)
    if not tokens:
        return None

    results = []
    n = len(tokens)
    sem = asyncio.Semaphore(BLAST_CONCURRENCY)
    connector = aiohttp.TCPConnector(limit=50, ssl=False)

    async def _bounded_send(session, tok):
        async with sem:
            return await send_like(session, enc_like_bytes, tok, url)

    async with aiohttp.ClientSession(connector=connector) as session:
        for start in range(0, total, batch):
            chunk = range(start, min(start + batch, total))
            tasks = [_bounded_send(session, tokens[i % n]) for i in chunk]
            res = await asyncio.gather(*tasks, return_exceptions=True)
            results.extend(res)
            if delay > 0 and start + batch < total:
                await asyncio.sleep(delay)

    dist = {}
    for r in results:
        k = r if isinstance(r, int) else (type(r).__name__ if isinstance(r, Exception) else "None")
        dist[k] = dist.get(k, 0) + 1
    log.info(f"BLAST | uid={uid} region={region} shots={total} batch={batch} delay={delay}s dist={dist}")
    return results


@app.route("/like", methods=["GET"])
def handle_like():
    uid_raw = request.args.get("uid", "").strip()
    region = request.args.get("region", "").upper().strip()
    t0 = datetime.now()

    if not uid_raw or not uid_raw.isdigit() or not region:
        log.warning("LIKE  | reject — invalid/missing uid or region")
        return jsonify({"error": "valid numeric uid and region are required"}), 400

    uid = int(uid_raw)
    log.info(f"LIKE  | uid={uid} region={region} → start")

    try:
        accounts = load_accounts(region)
        fallback_tokens = load_fallback_tokens(region)
        source_file = _account_file(region) if accounts else _token_file(region)
        token_count = len(accounts) if accounts else len(fallback_tokens)
        if not token_count:
            raise Exception("could not load accounts or tokens for this region")

        primary_list = asyncio.run(_resolve_tokens(accounts, fallback_tokens, limit_first=5))
        if not primary_list:
            raise Exception("could not obtain valid JWT token")
        primary = primary_list[0]

        enc = enc_uid(uid)
        if not enc:
            raise Exception("failed to encrypt uid")

        base_url = get_client_url(region)
        like_url = base_url + "/LikeProfile"

        before = fetch_player(enc, region, primary)
        if before is None:
            raise Exception("could not fetch player info (check uid / region)")

        bj = json.loads(MessageToJson(before))
        before_likes = int(bj.get("AccountInfo", {}).get("Likes", 0) or 0)

        asyncio.run(blast_likes(uid, region, like_url, accounts, fallback_tokens))

        after = fetch_player(enc, region, primary)
        if after is None:
            raise Exception("could not fetch player info after likes")

        aj = json.loads(MessageToJson(after))
        acct = aj.get("AccountInfo", {})
        after_likes = int(acct.get("Likes", 0) or 0)
        player_uid = int(acct.get("UID", 0) or 0)
        player_name = str(acct.get("PlayerNickname", ""))
        player_region = str(acct.get("PlayerRegion", region))
        try:
            player_level = int(acct.get("Levels", 0) or 0)
        except Exception:
            player_level = 0

        gained = after_likes - before_likes
        status = 1 if gained != 0 else 2

        ms = int((datetime.now() - t0).total_seconds() * 1000)
        log.info(
            f"LIKE  | uid={uid} region={region} file={source_file} tokens={token_count} "
            f"before={before_likes} after={after_likes} gained=+{gained} status={status} time={ms}ms"
        )

        return app.response_class(
            response=json.dumps({
                "LikesGivenByAPI": gained,
                "LikesafterCommand": after_likes,
                "LikesbeforeCommand": before_likes,
                "PlayerNickname": player_name,
                "Level": player_level,
                "Region": player_region,
                "UID": player_uid,
                "status": status,
                "version": RELEASE_VERSION,
                "URLusedForLike": base_url,
                "TokenCount": token_count,
                "Owner": "zexxyh4x",
            }),
            status=200,
            mimetype="application/json",
        )

    except Exception as e:
        ms = int((datetime.now() - t0).total_seconds() * 1000)
        log.error(f"LIKE  | uid={uid} region={region} failed in {ms}ms — {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/", methods=["GET"])
def home():
    here = os.path.dirname(os.path.abspath(__file__))
    f = os.path.join(here, "index.html")
    if os.path.exists(f):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                page = fh.read()
            page = page.replace("{{VERSION}}", RELEASE_VERSION)
            page = page.replace("{{TIME}}", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            return page, 200, {"Content-Type": "text/html; charset=utf-8"}
        except Exception as e:
            log.error(f"HOME  | index.html error={e}")

    return jsonify({
        "status": "online",
        "message": "zexxyh4x FF Like API is running",
        "version": RELEASE_VERSION,
        "endpoints": {"like": "/like?uid=<uid>&region=<REGION>", "status": "/status"},
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }), 200


@app.route("/status", methods=["GET"])
def status():
    return jsonify({
        "status": "online",
        "version": RELEASE_VERSION,
        "api": "zexxyh4x FF Like API",
        "cached_tokens": len(TOKEN_CACHE),
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }), 200


if __name__ == "__main__":
    print(f"zexxyh4x FF Like API | {RELEASE_VERSION} | http://{HOST}:{PORT}")
    print("servers: IND BR US SAC NA BD")
    app.run(host=HOST, port=PORT, debug=False, use_reloader=False)
