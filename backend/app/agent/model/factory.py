from abc import ABC, abstractmethod
from typing import Optional
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from app.agent.utils.config_handler import model_config

import httpx
REQUEST_TIMEOUT = httpx.Timeout(connect=10, read=120, write=10, pool=10)
CONNECTION_LIMITS = httpx.Limits(max_connections=16, max_keepalive_connections=8)

# localhost requests bypass system proxies. Identity encoding preserves llama.cpp compatibility.
HTTP_OPTIONS = {
    "timeout": REQUEST_TIMEOUT,
    "limits": CONNECTION_LIMITS,
    "trust_env": False,
    "headers": {"Accept-Encoding": "identity"},
}
_sync_client = httpx.Client(**HTTP_OPTIONS)
_async_client = httpx.AsyncClient(**HTTP_OPTIONS)


async def close_model_clients() -> None:
    try:
        await _async_client.aclose()
    finally:
        _sync_client.close()


class BaseModelFactory(ABC):
    @abstractmethod
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        pass

class ChatModelFactory(BaseModelFactory):
    def generator(self, temperature: float = 0.5) -> Optional[Embeddings | BaseChatModel]:
        return ChatOpenAI(
            model=model_config["chat_model_name"],
            base_url="http://127.0.0.1:8080/v1",
            api_key="sk-no-key-required",
            temperature=temperature,
            timeout=REQUEST_TIMEOUT,
            http_client=_sync_client,
            http_async_client=_async_client,
        )
    
class EmbeddingFactory(BaseModelFactory):
    def generator(self) -> Optional[Embeddings | BaseChatModel]:
        return OpenAIEmbeddings(
            model=model_config["embedding_model_name"],
            base_url="http://127.0.0.1:8081/v1",
            api_key="sk-no-key-required",
            request_timeout=REQUEST_TIMEOUT,
            http_client=_sync_client,
            http_async_client=_async_client,
            check_embedding_ctx_length=False,  # 关掉 tiktoken 本地分词，发原始文本给 m3e
        )
    
chat_model = ChatModelFactory().generator()
# supervisor 只做意图路由，用低温保证确定性，避免随机选错子助手
supervisor_model = ChatModelFactory().generator(temperature=0.1)
embedding_model = EmbeddingFactory().generator()
