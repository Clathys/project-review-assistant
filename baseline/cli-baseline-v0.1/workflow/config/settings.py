
import os
from pathlib import Path

from dotenv import load_dotenv


# 获取项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 加载项目根目录下的 .env
load_dotenv(PROJECT_ROOT / ".env")


def get_llm_settings():
    """
    读取大模型 API 配置。
    """

    api_key = os.getenv("LLM_API_KEY")
    base_url = os.getenv("LLM_BASE_URL")
    model = os.getenv("LLM_MODEL")

    timeout = int(os.getenv("LLM_TIMEOUT", "60"))

    # 检查必要配置
    if not api_key:
        raise ValueError("缺少 LLM_API_KEY")

    if not base_url:
        raise ValueError("缺少 LLM_BASE_URL")

    if not model:
        raise ValueError("缺少 LLM_MODEL")

    if timeout <= 0:
        raise ValueError("LLM_TIMEOUT 必须大于 0")

    return {
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "timeout": timeout
    }
