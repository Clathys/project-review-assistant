
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from openai import DefaultHttpxClient, OpenAI, OpenAIError

from config.settings import get_llm_settings


_review_models = ContextVar("review_models", default=None)


@contextmanager
def capture_review_models():
    identities = []
    token = _review_models.set(identities)
    try:
        yield identities
    finally:
        _review_models.reset(token)


def api_origin(url):
    parsed = urlsplit(url)
    default_port = {"http": 80, "https": 443}.get(parsed.scheme)
    return parsed.scheme, parsed.hostname, parsed.port if parsed.port is not None else default_port


class LLMClient:
    """
    通用大模型 API 客户端。

    支持兼容 OpenAI Chat Completions
    接口格式的服务商。
    """

    def __init__(self):

        settings = get_llm_settings()

        self.model = settings["model"]
        allowed_origin = api_origin(settings["base_url"])

        def verify_destination(request):
            if api_origin(str(request.url)) != allowed_origin:
                raise RuntimeError("模型请求的目标与配置的 API 地址不一致，已停止发送。")

        try:
            self.client = OpenAI(
                api_key=settings["api_key"],
                base_url=settings["base_url"],
                timeout=settings["timeout"],
                max_retries=2,
                http_client=DefaultHttpxClient(event_hooks={"request": [verify_destination]})
            )
        except ImportError as error:
            if error.name != "socksio" and "socksio" not in str(error):
                raise
            raise RuntimeError(
                "当前 SOCKS 代理缺少 socksio。请在项目虚拟环境中运行 python -m pip install -r requirements.txt。"
            ) from error

    def chat(self, user_prompt, system_prompt=None):
        """
        发送对话请求，并返回模型文本回答。
        """

        messages = []

        if system_prompt:
            messages.append({
                "role": "system",
                "content": system_prompt
            })

        messages.append({
            "role": "user",
            "content": user_prompt
        })

        try:

            response = self.client.chat.completions.create(
    model=self.model,
    messages=messages,
    extra_body={
        "thinking": {
            "type": "disabled"
        }
    }
)

            content = response.choices[0].message.content

            if not content:
                raise ValueError("模型返回了空内容")

            identities = _review_models.get()
            if identities is not None:
                identity = {"requested": self.model, "reported": getattr(response, "model", None) or None}
                if identity not in identities:
                    identities.append(identity)

            return content

        except OpenAIError as error:

            raise RuntimeError(
                f"模型 API 调用失败：{error}"
            ) from error


def main():
    """
    简单测试模型连接。
    """

    try:

        llm = LLMClient()

        result = llm.chat(
            system_prompt="你是一个严谨的研发项目审查助手。",
            user_prompt="请用一句话介绍你能做什么。"
        )

        print("模型连接成功！")
        print("模型回答：")
        print(result)

    except Exception as error:

        print(f"测试失败：{error}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
