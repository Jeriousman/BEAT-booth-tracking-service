import os
from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
import logging
import logging.handlers   
import traceback
from pathlib import Path

###############################################
#               Logger Setting                #
###############################################
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
os.makedirs('logs', exist_ok=True)
log_fileHandler = logging.handlers.RotatingFileHandler(
    filename='logs/slack_app.log',
    maxBytes=1024000,
    backupCount=3,
    mode='a')

log_fileHandler.setFormatter(formatter)
logger.addHandler(log_fileHandler)

load_dotenv()

# booth_ids 폴더 경로
BOOTHS_DIR = os.getenv("BOOTHS_DIR", "booth_ids")

app = App(
    token=os.environ["SLACK_BOT_TOKEN"],
    signing_secret=os.environ["SLACK_SIGNING_SECRET"]
)


def read_all_booths() -> str:
    """booth_ids 폴더 내의 모든 booth_*.txt 파일을 읽어서 합침"""
    
    # 폴더가 없으면
    if not os.path.exists(BOOTHS_DIR):
        return f"❌ `{BOOTHS_DIR}` 폴더가 없습니다."
    
    # booth_*.txt 파일 찾기
    booth_files = sorted(Path(BOOTHS_DIR).glob("booth_*.txt"))
    
    if not booth_files:
        return f"❌ `{BOOTHS_DIR}` 폴더에 booth_*.txt 파일이 없습니다."
    
    # 결과를 담을 리스트
    results = []
    total_booths = 0
    
    # 각 파일 읽기
    for filepath in booth_files:
        try:
            # 파일명 추출 (예: booth_broker1_example_com.txt)
            filename = filepath.name
            
            with open(filepath, "r", encoding="utf-8") as f:
                content = f.read().strip()
            
            if not content:
                results.append(f"📄 *{filename}*\n  └ (내용 없음)\n")
                continue
            
            # 줄 수 세기
            lines = [line for line in content.split('\n') if line.strip()]
            booth_count = len(lines)
            total_booths += booth_count
            
            # 파일명과 내용 추가
            results.append(f"📄 *{filename}* ({booth_count}개)\n{content}\n")
            
        except Exception as e:
            logger.error(f"Error reading {filepath}: {e}")
            results.append(f"📄 *{filename}*\n  └ ❌ 읽기 오류: {e}\n")
    
    # 최종 결과 조합
    header = f"🎪 *전체 Booth 현황* (총 {total_booths}개)\n{'='*50}\n\n"
    return header + "\n".join(results)


def read_all_booths_simple() -> str:
    """모든 booth를 하나의 목록으로 통합 (파일 구분 없이)"""
    
    if not os.path.exists(BOOTHS_DIR):
        return f"❌ `{BOOTHS_DIR}` 폴더가 없습니다."
    
    booth_files = sorted(Path(BOOTHS_DIR).glob("booth_*.txt"))
    
    if not booth_files:
        return f"❌ `{BOOTHS_DIR}` 폴더에 booth_*.txt 파일이 없습니다."
    
    # 모든 booth를 하나의 dict로 합치기 (중복 제거)
    all_booths = {}
    
    for filepath in booth_files:
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    
                    parts = line.split("\t", 1)
                    if len(parts) == 2:
                        booth_id, timestamp = parts[0].strip(), parts[1].strip()
                        if booth_id:
                            # 같은 booth_id가 여러 파일에 있으면 최신 것으로
                            if booth_id not in all_booths or timestamp > all_booths[booth_id]:
                                all_booths[booth_id] = timestamp
        except Exception as e:
            logger.error(f"Error reading {filepath}: {e}")
    
    if not all_booths:
        return "📭 활성화된 Booth가 없습니다."
    
    # 정렬해서 출력
    # lines = [f"{booth_id}\t{timestamp}" for booth_id, timestamp in sorted(all_booths.items())]
    lines = [f"{booth_id}," for booth_id, timestamp in sorted(all_booths.items())]
    
    return f"🎪 *전체 Booth 현황* (총 {len(all_booths)}개)\n\n" + "\n".join(lines)


@app.message("")  # DM/채널 메시지 모두 받을 수 있음
def handle_message(message, say):
    text = (message.get("text") or "").lower()
    logger.info(f"Message from Slack: {text}")
    
    # 옵션 1: 파일별로 구분해서 보여주기
    if "파일별" in text or "구분" in text:
        content = read_all_booths()
    # 옵션 2: 모든 booth를 하나로 합쳐서 보여주기 (기본)
    else:
        content = read_all_booths_simple()
    
    # 슬랙 메시지 길이 제한 (40000자) 체크
    if len(content) > 35000:
        # 너무 길면 파일로 전송
        say(text="⚠️ 결과가 너무 깁니다. 파일로 전송합니다.")
        
        # 임시 파일 생성
        temp_file = "/tmp/booth_list.txt"
        with open(temp_file, "w", encoding="utf-8") as f:
            f.write(content)
        
        # 파일 업로드 (Slack API v2 방식)
        try:
            app.client.files_upload_v2(
                channel=message['channel'],
                file=temp_file,
                title="Booth 목록",
                initial_comment="📋 전체 Booth 목록입니다."
            )
        except Exception as e:
            logger.error(f"File upload error: {e}")
            say(text=f"❌ 파일 업로드 실패: {e}")
    else:
        # 일반 메시지로 전송
        say(text=f"```{content}```")


@app.event("app_mention")
def handle_mention(event, say):
    """앱 멘션 시에도 응답"""
    logger.info(f"App mentioned: {event}")
    content = read_all_booths_simple()
    say(text=f"```{content}```")


if __name__ == "__main__":
    try:
        logger.info("Start App")
        logger.info(f"Watching directory: {BOOTHS_DIR}")
        SocketModeHandler(
            app,
            os.environ["SLACK_APP_TOKEN"]
        ).start()
    except:
        logger.error(traceback.format_exc())