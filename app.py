# zexxyh4x Free Fire Like API — OB56
# Author: zexxyh4x

from flask import Flask, request, jsonify
import asyncio, os, sys, json, binascii, logging, warnings
import requests, aiohttp
from datetime import datetime

warnings.filterwarnings("ignore")
try:
    import urllib3
    urllib3.disable_warnings()
except Exception:
    pass

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from google.protobuf.json_format import MessageToJson
from google.protobuf.message import DecodeError

import like_pb2
import uid_generator_pb2
import visit_count_pb2

RELEASE_VERSION = "OB56"
HOST = "0.0.0.0"
PORT = 5000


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
# Seed "zexxyh4x" → LCG keystream → XOR → plaintext key/IV at import time.
_ZZX_SEED = "zexxyh4x"
_ZZX_KEY_BLOB = bytes.fromhex("014234a3b1f193f681a9be2621187b68")
_ZZX_IV_BLOB  = bytes.fromhex("410e60addfd99bfdc1b5d63217413f22")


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
_IV  = _unlock(_ZZX_IV_BLOB)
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


def _token_file(region):
    if region == "IND":
        return "token_ind.json"
    if region in ("BR", "US", "SAC", "NA"):
        return "token_br.json"
    return "token_bd.json"


def load_tokens(region):
    try:
        with open(_token_file(region), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log.error(f"TOKENS | region={region} error={e}")
        return None


def build_like_payload(uid, region):
    m = like_pb2.like()
    m.uid = int(uid)
    m.region = region
    return m.SerializeToString()


def build_uid_payload(uid):
    m = uid_generator_pb2.uid_generator()
    m.saturn_ = int(uid)
    m.garena = 1
    return m.SerializeToString()


def enc_uid(uid):
    try:
        return zexxyh4x_encrypt(build_uid_payload(uid))
    except Exception as e:
        log.error(f"ENC   | uid={uid} error={e}")
        return None


def decode_protobuf(data):
    try:
        info = visit_count_pb2.Info()
        info.ParseFromString(data)
        return info
    except Exception as e:
        log.error(f"PROTO | error={e}")
        return None


def _headers(token):
    return {
        'User-Agent': "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
        'Connection': "Keep-Alive",
        'Accept-Encoding': "gzip",
        'Authorization': f"Bearer {token}",
        'Content-Type': "application/x-www-form-urlencoded",
        'Expect': "100-continue",
        'X-Unity-Version': "2018.4.11f1",
        'X-GA': "v1 1",
        'ReleaseVersion': RELEASE_VERSION,
    }


def fetch_player(enc_uid_hex, region, token):
    url = get_client_url(region) + "/GetPlayerPersonalShow"
    try:
        r = requests.post(
            url,
            data=bytes.fromhex(enc_uid_hex),
            headers=_headers(token),
            verify=False,
            timeout=15,
        )
        return decode_protobuf(r.content)
    except Exception as e:
        log.error(f"FETCH | region={region} error={e}")
        return None


async def send_like(enc_uid_hex, token, url):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(
                url,
                data=bytes.fromhex(enc_uid_hex),
                headers=_headers(token),
                timeout=aiohttp.ClientTimeout(total=15),
                ssl=False,
            ) as r:
                return r.status
    except Exception as e:
        log.error(f"SEND  | error={e}")
        return None


async def blast_likes(uid, region, url, total=220, batch=5, delay=0.4):
    payload = build_like_payload(uid, region)
    enc = zexxyh4x_encrypt(payload)

    tokens = load_tokens(region)
    if not tokens:
        return None

    results = []
    n = len(tokens)

    for start in range(0, total, batch):
        chunk = range(start, min(start + batch, total))
        tasks = [
            send_like(enc, tokens[i % n]["token"], url)
            for i in chunk
        ]
        res = await asyncio.gather(*tasks, return_exceptions=True)
        results.extend(res)
        await asyncio.sleep(delay)

    dist = {}
    for r in results:
        k = r if isinstance(r, int) else (type(r).__name__ if isinstance(r, Exception) else "None")
        dist[k] = dist.get(k, 0) + 1
    log.info(
        f"BLAST | uid={uid} region={region} shots={total} "
        f"batch={batch} delay={delay}s dist={dist}"
    )
    return results


@app.route('/like', methods=['GET'])
def handle_like():
    uid = request.args.get("uid")
    region = request.args.get("region", "").upper()
    t0 = datetime.now()

    if not uid or not region:
        log.warning("LIKE  | reject — missing uid/region")
        return jsonify({"error": "uid and region are required"}), 400

    log.info(f"LIKE  | uid={uid} region={region} → start")

    try:
        tokens = load_tokens(region)
        if not tokens:
            raise Exception("could not load tokens for this region")

        token_file = _token_file(region)
        token_count = len(tokens)

        primary = tokens[0]['token']
        enc = enc_uid(uid)
        if not enc:
            raise Exception("failed to encrypt uid")

        base_url = get_client_url(region)
        like_url = base_url + "/LikeProfile"

        before = fetch_player(enc, region, primary)
        if before is None:
            raise Exception("could not fetch player info (check uid / region)")

        bj = json.loads(MessageToJson(before))
        before_likes = int(bj.get('AccountInfo', {}).get('Likes', 0) or 0)

        asyncio.run(blast_likes(uid, region, like_url))

        after = fetch_player(enc, region, primary)
        if after is None:
            raise Exception("could not fetch player info after likes")

        aj = json.loads(MessageToJson(after))
        acct = aj.get('AccountInfo', {})
        after_likes = int(acct.get('Likes', 0) or 0)
        player_uid = int(acct.get('UID', 0) or 0)
        player_name = str(acct.get('PlayerNickname', ''))
        player_region = str(acct.get('PlayerRegion', region))
        try:
            player_level = int(acct.get('Levels', 0) or 0)
        except Exception:
            player_level = 0

        gained = after_likes - before_likes
        status = 1 if gained != 0 else 2

        ms = int((datetime.now() - t0).total_seconds() * 1000)
        log.info(
            f"LIKE  | uid={uid} region={region} "
            f"file={token_file} tokens={token_count} "
            f"before={before_likes} after={after_likes} gained=+{gained} "
            f"status={status} time={ms}ms"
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
            mimetype='application/json',
        )

    except Exception as e:
        ms = int((datetime.now() - t0).total_seconds() * 1000)
        log.error(f"LIKE  | uid={uid} region={region} failed in {ms}ms — {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/', methods=['GET'])
def home():
    here = os.path.dirname(os.path.abspath(__file__))
    f = os.path.join(here, "index.html")

    if os.path.exists(f):
        try:
            with open(f, "r", encoding="utf-8") as fh:
                page = fh.read()
            page = page.replace("{{VERSION}}", RELEASE_VERSION)
            page = page.replace("{{TIME}}", datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            return page, 200, {'Content-Type': 'text/html; charset=utf-8'}
        except Exception as e:
            log.error(f"HOME  | index.html error={e}")

    return jsonify({
        "status": "online",
        "message": "zexxyh4x FF Like API is running",
        "version": RELEASE_VERSION,
        "endpoints": {
            "like": "/like?uid=<uid>&region=<REGION>",
            "status": "/status",
        },
        "timestamp": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }), 200


@app.route('/status', methods=['GET'])
def status():
    return jsonify({
        "status": "online",
        "version": RELEASE_VERSION,
        "api": "zexxyh4x FF Like API",
        "timestamp": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }), 200


if __name__ == '__main__':
    print(f"zexxyh4x FF Like API | {RELEASE_VERSION} | http://{HOST}:{PORT}")
    print("servers: IND BR US SAC NA BD")
    app.run(host=HOST, port=PORT, debug=False, use_reloader=False)