#!/usr/bin/env python3
import json
import os
import sys
import time
from typing import Set, Dict, Tuple
import paho.mqtt.client as mqtt
import logging
import logging.handlers   
###############################################
#               Logger Setting                #
###############################################
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
os.makedirs('logs',exist_ok=True)
log_fileHandler = logging.handlers.RotatingFileHandler(
    filename='logs/booth_tracking.log',
    maxBytes=1024000,
    backupCount=3,
    mode='a')

log_fileHandler.setFormatter(formatter)
logger.addHandler(log_fileHandler)


BROKER_HOST = os.getenv("MQTT_HOST", "mqtt4.beatcorp.io")
BROKER_PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC = os.getenv("MQTT_TOPIC", "beat/booth/+/hello")

OUT_PATH = os.getenv("BOOTH_OUT", "booths.txt")

# 파일 쓰기 디바운스(초): 메시지가 폭주해도 너무 자주 디스크 쓰지 않게
FLUSH_EVERY_SEC = float(os.getenv("FLUSH_EVERY_SEC", "0.1"))

# booth_id -> (timestamp_str, last_update_monotonic)
last_seen: Dict[str, str] = {}
dirty = False
last_flush_mono = 0.0

def load_existing(path: str) -> Dict[str, str]:
    data: Dict[str, str] = {}
    if not os.path.exists(path):
        return data
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            # booth_id \t timestamp
            parts = line.split("\t", 1)
            if len(parts) == 2:
                booth_id, ts = parts[0].strip(), parts[1].strip()
                if booth_id and ts:
                    data[booth_id] = ts
    return data

def atomic_write_txt(path: str, mapping: Dict[str, str]) -> None:
    # 임시 파일에 쓰고 os.replace로 원자적 교체
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        # 보기 좋게 booth_id 정렬(원치 않으면 sorted 제거)
        for booth_id in sorted(mapping.keys()):
            f.write(f"{booth_id}\t{mapping[booth_id]}\n")
        f.flush() # Python 유저 공간 버퍼 → OS 커널 버퍼로 강제 밀어냄.
        os.fsync(f.fileno()) # OS 커널 버퍼 → 디스크에 실제 기록 완료될 때까지 대기.파일 내용이 디스크에 있음이 보장됨
    os.replace(tmp_path, path)

def extract_timestamp(data: dict) -> str:
    # 메시지에 timestamp가 없거나 형식이 이상하면 수신 시각으로 대체
    ts = data.get("timestamp")
    if isinstance(ts, str) and ts.strip():
        return ts.strip()
    # fallback: 로컬 시간 문자열
    # (원하면 UTC로 바꿔줄 수도 있음)
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())

def on_connect(client, userdata, flags, rc, properties=None):
    if rc == 0:
        logger.info(f"[OK] Connected. Subscribing: {TOPIC}")
        client.subscribe(TOPIC, qos=0)
    else:
        logger.error(f"[ERR] Connect failed rc={rc}", file=sys.stderr)

def on_message(client, userdata, msg):
    global dirty
    try:
        payload = msg.payload.decode("utf-8", errors="replace")
        data = json.loads(payload)
    except Exception:
        return  # JSON 아니면 무시

    booth_id = data.get("booth_id")
    if not isinstance(booth_id, str) or not booth_id.strip():
        return
    booth_id = booth_id.strip()

    ts = extract_timestamp(data)

    # 값이 바뀐 경우에만 dirty 처리 (파일 업데이트 대상)
    prev = last_seen.get(booth_id)
    if prev != ts:
        last_seen[booth_id] = ts
        dirty = True
        # 새 booth가 등장했거나 timestamp 갱신된 경우 로그
        if prev is None:
            logger.info(f"[NEW] {booth_id}  last_seen={ts}")
        else:
            pass
            #print(f"[UPD] {booth_id}  last_seen={ts}")

def maybe_flush():
    global dirty, last_flush_mono
    if not dirty:
        return
    now_mono = time.monotonic()
    if (now_mono - last_flush_mono) < FLUSH_EVERY_SEC:
        return

    atomic_write_txt(OUT_PATH, last_seen)
    last_flush_mono = now_mono
    dirty = False
    # print(f"[SAVE] wrote {len(last_seen)} booths -> {OUT_PATH}")

def main():
    global last_seen, last_flush_mono

    last_seen = load_existing(OUT_PATH)
    logger.info(f"Broker: {BROKER_HOST}:{BROKER_PORT}")
    logger.info(f"Topic : {TOPIC}")
    logger.info(f"Out   : {OUT_PATH} (loaded {len(last_seen)} booths)")
    logger.info(f"Flush : every ~{FLUSH_EVERY_SEC}s when changed")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    client.on_connect = on_connect
    client.on_message = on_message

    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect(BROKER_HOST, BROKER_PORT, keepalive=60)

    # 네트워크 루프는 백그라운드로 돌리고, 메인에서 주기적으로 flush
    client.loop_start()
    try:
        while True:
            maybe_flush()
            time.sleep(0.0005)
    except KeyboardInterrupt:
        logger.error("\n[EXIT] flushing...")
        # 종료 직전 한 번 더 저장
        atomic_write_txt(OUT_PATH, last_seen)
    finally:
        client.loop_stop()
        client.disconnect()

if __name__ == "__main__":
    main()
