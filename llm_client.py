"""Gemini API 클라이언트: 텍스트 생성과 임베딩.

키는 .env의 GEMINI_API_KEY에서 읽는다. 모델은 환경변수로 바꿀 수 있다.
"""
import os
import re
import time

from dotenv import load_dotenv

load_dotenv()

GEN_MODEL = os.environ.get("GEMINI_GEN_MODEL", "gemini-3.5-flash-lite")
EMBED_MODEL = os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = int(os.environ.get("GEMINI_EMBED_DIM", "768"))
MAX_RETRIES = 4
EMBED_BATCH = 50

_client = None


class LLMError(Exception):
    """LLM/임베딩 호출 실패를 하나의 예외로 감싼다."""

#처음 한 번만 .env의 GEMINI_API_KEY로 클라이언트를 만들어 재사용합니다
def _get_client():
    global _client
    if _client is None:
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise LLMError("GEMINI_API_KEY가 설정되지 않았습니다. .env 파일을 확인하세요.")
        from google import genai
        _client = genai.Client(api_key=key)
    return _client

#대기 시간을 정합니다. 오류 메시지에 서버가 알려준 재시도 시간이 있으면 
#그 값(+1초, 최대 40초), 429면 15초, 그 외는 지수 백오프입니다.
def _retry_delay(exc, attempt):
    """429(분당 한도)는 서버가 알려 준 대기 시간을 따르고, 그 외 일시 오류는 지수 백오프로 기다린다."""
    msg = str(exc)
    m = re.search(r"retry(?:Delay)?\D{0,12}(\d+(?:\.\d+)?)\s*s", msg, re.I)
    if m:
        return min(float(m.group(1)) + 1, 40)
    return 15 if getattr(exc, "code", None) == 429 else 2 ** attempt * 2

#429/5xx면 최대 4회 재시도하고, 그 외 오류나 소진 시 LLMError로 통일합니다.
def _retry(fn):
    """일시적 오류(429/5xx)는 재시도하고, 그 외에는 바로 LLMError로 변환한다."""
    last = None
    for attempt in range(MAX_RETRIES):
        try:
            return fn()
        except LLMError:
            raise
        except Exception as e:  # SDK 예외 종류가 다양해 넓게 잡는다
            last = e
            code = getattr(e, "code", None) or getattr(e, "status_code", None)
            if code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                time.sleep(_retry_delay(e, attempt))
                continue
            break
    raise LLMError(f"Gemini 호출 실패: {type(last).__name__}: {str(last)[:200]}") from last

#빈 프롬프트를 거르고 generate_content를 호출해 텍스트를 반환합니다. 
#빈 응답도 오류로 봅니다.
def generate_text(prompt, system=None, temperature=0.3):
    """프롬프트로 텍스트를 생성해 문자열로 반환한다."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise LLMError("프롬프트가 비어 있습니다.")
    from google.genai import types
    client = _get_client()
    config = types.GenerateContentConfig(system_instruction=system, temperature=temperature)

    def call():
        res = client.models.generate_content(model=GEN_MODEL, contents=prompt, config=config)
        text = (res.text or "").strip()
        if not text:
            raise LLMError("모델이 빈 응답을 반환했습니다.")
        return text

    return _retry(call)

#텍스트 목록을 50개씩 묶어 임베딩합니다(768차원 지정).
def get_embeddings(texts, task_type="RETRIEVAL_DOCUMENT"):
    """여러 텍스트를 임베딩해 float 리스트의 리스트로 반환한다."""
    if not texts or not all(isinstance(t, str) and t.strip() for t in texts):
        raise LLMError("임베딩할 텍스트가 비어 있거나 문자열이 아닙니다.")
    from google.genai import types
    client = _get_client()
    config = types.EmbedContentConfig(task_type=task_type, output_dimensionality=EMBED_DIM)
    out = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]

        def call(batch=batch):
            res = client.models.embed_content(model=EMBED_MODEL, contents=batch, config=config)
            return [list(e.values) for e in res.embeddings]

        out.extend(_retry(call))
    return out

#텍스트 하나용 래퍼. 질문에는 task_type="RETRIEVAL_QUERY"를 씁니다.
def get_embedding(text, task_type="RETRIEVAL_DOCUMENT"):
    """텍스트 하나를 임베딩한다. 질문 임베딩에는 task_type='RETRIEVAL_QUERY'를 쓴다."""
    return get_embeddings([text], task_type=task_type)[0]
