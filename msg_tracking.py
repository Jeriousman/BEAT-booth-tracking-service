#!/usr/bin/env python3
import json
import os
import sys
import time
import threading
from typing import Dict
import paho.mqtt.client as mqtt
import logging
import logging.handlers

###############################################
#               Logger Setting                #
###############################################
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
os.makedirs('logs', exist_ok=True)
log_fileHandler = logging.handlers.RotatingFileHandler(
    filename='logs/booth_tracking.log',
    maxBytes=1024000,
    backupCount=3,
    mode='a')

log_fileHandler.setFormatter(formatter)
logger.addHandler(log_fileHandler)

# 5개 브로커 호스트 설정
BROKER_HOSTS = [
    "mqtt.beatcorp.io", 
    "mqtt1.beatcorp.io", 
    "mqtt2.beatcorp.io", 
    "mqtt3.beatcorp.io", 
    "mqtt4.beatcorp.io", 
    "mqtt5.beatcorp.io"
    ]


BROKER_PORT = int(os.getenv("MQTT_PORT", "1883"))
TOPIC = os.getenv("MQTT_TOPIC", "beat/booth/+/hello")

# 파일 쓰기 디바운스(초)
FLUSH_EVERY_SEC = float(os.getenv("FLUSH_EVERY_SEC", "0.1"))


class BrokerSubscriber:
    """각 브로커별로 독립적인 구독을 관리하는 클래스"""
    
    def __init__(self, broker_host: str, broker_port: int, topic: str):
        self.broker_host = broker_host
        self.broker_port = broker_port
        self.topic = topic
        
        # 호스트명에서 파일명 생성 (도메인이나 IP 주소 처리)
        host_name = broker_host.split('.')[0]
        self.out_path = f"booth_ids/booth_{host_name}.txt"
        
        # booth_id -> timestamp_str
        self.last_seen: Dict[str, str] = {}
        self.dirty = False
        self.last_flush_mono = 0.0
        self.lock = threading.Lock()  # 스레드 안전성을 위한 lock
        
        # MQTT 클라이언트
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        
        # 기존 데이터 로드
        self.last_seen = self._load_existing()
        
        self.running = False
        self.thread = None
        
    def _load_existing(self) -> Dict[str, str]:
        """기존 파일에서 데이터 로드"""
        data: Dict[str, str] = {}
        if not os.path.exists(self.out_path):
            return data
        try:
            with open(self.out_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split("\t", 1)
                    if len(parts) == 2:
                        booth_id, ts = parts[0].strip(), parts[1].strip()
                        if booth_id and ts:
                            data[booth_id] = ts
        except Exception as e:
            logger.error(f"[{self.broker_host}] Error loading existing file: {e}")
        return data
    
    def _atomic_write_txt(self, mapping: Dict[str, str]) -> None:
        """원자적 파일 쓰기"""
        tmp_path = self.out_path + ".tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                for booth_id in sorted(mapping.keys()):
                    f.write(f"{booth_id}\t{mapping[booth_id]}\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.out_path)
        except Exception as e:
            logger.error(f"[{self.broker_host}] Error writing file: {e}")
    
    def _extract_timestamp(self, data: dict) -> str:
        """메시지에서 timestamp 추출"""
        ts = data.get("timestamp")
        if isinstance(ts, str) and ts.strip():
            return ts.strip()
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    
    def _on_connect(self, client, userdata, flags, rc, properties=None):
        """MQTT 연결 콜백"""
        if rc == 0:
            logger.info(f"[{self.broker_host}] Connected. Subscribing: {self.topic}")
            client.subscribe(self.topic, qos=0)
        else:
            logger.error(f"[{self.broker_host}] Connect failed rc={rc}")
    
    def _on_message(self, client, userdata, msg):
        """MQTT 메시지 수신 콜백"""
        try:
            payload = msg.payload.decode("utf-8", errors="replace")
            data = json.loads(payload)
        except Exception:
            return
        
        booth_id = data.get("booth_id")
        if not isinstance(booth_id, str) or not booth_id.strip():
            return
        booth_id = booth_id.strip()
        
        ts = self._extract_timestamp(data)
        
        with self.lock:
            prev = self.last_seen.get(booth_id)
            if prev != ts:
                self.last_seen[booth_id] = ts
                self.dirty = True
                if prev is None:
                    logger.info(f"[{self.broker_host}] [NEW] {booth_id}  last_seen={ts}")
    
    def _maybe_flush(self):
        """필요시 파일에 flush"""
        with self.lock:
            if not self.dirty:
                return
            
            now_mono = time.monotonic()
            if (now_mono - self.last_flush_mono) < FLUSH_EVERY_SEC:
                return
            
            self._atomic_write_txt(self.last_seen)
            self.last_flush_mono = now_mono
            self.dirty = False
    
    def _run(self):
        """스레드 메인 루프"""
        logger.info(f"[{self.broker_host}] Starting subscriber thread")
        logger.info(f"[{self.broker_host}] Broker: {self.broker_host}:{self.broker_port}")
        logger.info(f"[{self.broker_host}] Topic : {self.topic}")
        logger.info(f"[{self.broker_host}] Out   : {self.out_path} (loaded {len(self.last_seen)} booths)")
        
        try:
            self.client.reconnect_delay_set(min_delay=1, max_delay=30)
            self.client.connect(self.broker_host, self.broker_port, keepalive=60)
            self.client.loop_start()
            
            while self.running:
                self._maybe_flush()
                time.sleep(0.05)
                
        except Exception as e:
            logger.error(f"[{self.broker_host}] Error in subscriber thread: {e}")
        finally:
            logger.info(f"[{self.broker_host}] Stopping subscriber thread")
            # 종료 직전 flush
            with self.lock:
                self._atomic_write_txt(self.last_seen)
            self.client.loop_stop()
            self.client.disconnect()
    
    def start(self):
        """구독 시작"""
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
    
    def stop(self):
        """구독 종료"""
        if not self.running:
            return
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)


def main():
    logger.info("=" * 60)
    logger.info("Starting Multi-Broker MQTT Subscriber")
    logger.info(f"Number of brokers: {len(BROKER_HOSTS)}")
    logger.info("=" * 60)
    
    # 각 브로커마다 subscriber 생성
    subscribers = []
    for broker_host in BROKER_HOSTS:
        subscriber = BrokerSubscriber(broker_host, BROKER_PORT, TOPIC)
        subscribers.append(subscriber)
        subscriber.start()
    
    logger.info(f"All {len(subscribers)} subscribers started")
    
    try:
        # 메인 스레드는 계속 대기
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("\n[EXIT] Stopping all subscribers...")
        for subscriber in subscribers:
            subscriber.stop()
        logger.info("All subscribers stopped")


if __name__ == "__main__":
    main()