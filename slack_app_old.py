import os
from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
import logging
import logging.handlers   
import traceback
###############################################
#               Logger Setting                #
###############################################
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
os.makedirs('logs',exist_ok=True)
log_fileHandler = logging.handlers.RotatingFileHandler(
    filename='logs/slack_app.log',
    maxBytes=1024000,
    backupCount=3,
    mode='a')

log_fileHandler.setFormatter(formatter)
logger.addHandler(log_fileHandler)

load_dotenv()

BOOTHS_FILE = os.getenv("BOOTHS_FILE", "booths.txt")
app = App(
    token=os.environ["SLACK_BOT_TOKEN"],
    signing_secret=os.environ["SLACK_SIGNING_SECRET"]
)

def read_booths() -> str:
    if not os.path.exists(BOOTHS_FILE):
        return "(booths.txt 없음)"
    with open(BOOTHS_FILE, "r", encoding="utf-8") as f:
        s = f.read().strip()
    return s or "(내용 없음)"


@app.message("")  # DM/채널 메시지 모두 받을 수 있음 (이벤트/스코프가 있을 때)
def handle_message(message, say):
    text = (message.get("text") or "").lower()
    logger.info(f"Message from Slack: {text}")

    content = read_booths()
    say(text=f"```{content}```")


if __name__ == "__main__":
    try:
        logger.info("Start App")
        SocketModeHandler(
            app,
            os.environ["SLACK_APP_TOKEN"]
        ).start()
    except:
        logger.error(traceback.format_exc())
