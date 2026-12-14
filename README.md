# ai-board-rag-mcp-agent

게시글을 근거로 답하는 AI 게시판 도우미 (RAG · MCP · Agent 실습). 작은 게시판 웹앱 위에 RAG, MCP Tool, Agent를 붙여
"글쓰기 → AI로 점검(중복 확인·관련 글·제목/태그 제안)" 통합 시나리오까지 구현했습니다.

## 1. 프로젝트 소개

- 개발 학습 Q&A 게시판(Flask + SQLite)에 게시글 34개와 댓글이 들어 있고, 이 글을 근거로 질문에 답하는 AI 도우미를 제공합니다.
- 질문 답변은 **RAG**(임베딩 검색 + 출처 표시), 기능 단위 도구는 **MCP 스타일 Tool**, 요청을 판단해 Tool을 고르는 것은 **Agent**가 맡습니다.
- 회원가입/로그인은 없고, 작성자는 임의 문자열입니다.

## 2. 사용 기술

| 영역 | 기술 |
|---|---|
| 백엔드 | Python 3.14, Flask 3 |
| DB | SQLite (`board.db`), 임베딩은 `rag_chunks` 테이블에 float32 BLOB로 저장 |
| LLM / 임베딩 | Google Gemini (`google-genai`), 생성 `gemini-3.5-flash-lite`, 임베딩 `gemini-embedding-001`(768차원) |
| 검색 | numpy 코사인 유사도 (별도 벡터 DB 없음) |
| 프론트엔드 | HTML + CSS + Vanilla JS (`fetch`), 해시 라우터 SPA |

## 3. 실행 방법과 환경 변수

```powershell
pip install -r requirements.txt
copy .env.example .env      # 그리고 .env 에 GEMINI_API_KEY 입력
python seed.py              # 샘플 게시글/댓글 삽입 (중복 실행 안전)
python rag.py               # 전체 게시글 임베딩 인덱싱 (최초 1회, 이후 글/댓글 작성 시 자동 갱신)
python app.py               # http://127.0.0.1:5000
```

| 환경 변수 | 설명 |
|---|---|
| `GEMINI_API_KEY` | (필수) Google AI Studio에서 발급한 키. `.env`에 저장하며 커밋하지 않습니다. |
| `GEMINI_GEN_MODEL` | (선택) 생성 모델, 기본 `gemini-3.5-flash-lite` |
| `GEMINI_EMBED_MODEL` / `GEMINI_EMBED_DIM` | (선택) 임베딩 모델 / 차원, 기본 `gemini-embedding-001` / 768 |
| `BOARD_DB_PATH` | (선택) DB 파일 경로 |

테스트: `python test_day2.py`, `python test_day3.py`, `python test_mcp.py`, `python test_agent.py` (실제 Gemini 호출, 키 필요)

MCP 서버 검증: `python mcp_client_test.py` — 클라이언트가 `mcp_server.py`를 자식 프로세스(stdio)로 실행해 Tool 목록 조회, 정상 호출, 오류 응답을 확인합니다. 서버만 직접 실행하려면 `python mcp_server.py`(표준 입출력으로 대기)입니다.

## 4. 웹 화면

| 화면 | 주소 | 설명 |
|---|---|---|
| 게시글 목록 | `#/` | 제목·작성자·태그·작성일, 글쓰기/AI 도우미 이동 |
| 게시글 상세 | `#/posts/<id>` | 본문, 댓글, 댓글 작성, **[AI 요약]**(본문+댓글 요약) |
| 게시글 작성 | `#/new` | 제목·작성자·본문·태그, **[AI로 점검]**(Agent 실행 → 6가지 결과, 제목/태그 적용 버튼) |
| AI 도우미 | `#/assistant` | 질문 → RAG 답변 + 클릭 가능한 참고 게시글(유사도 표시) |

## 5. API 목록

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/posts` | 게시글 목록(최신순) |
| GET | `/api/posts/<id>` | 게시글 상세(본문+댓글) |
| POST | `/api/posts` | 게시글 작성 `{title, body, author, tags}` (저장 후 자동 임베딩) |
| POST | `/api/posts/<id>/comments` | 댓글 작성 `{author, body}` (저장 후 해당 글 임베딩 갱신) |
| POST | `/api/posts/<id>/summarize` | 본문+댓글 요약 |
| POST | `/api/rag/ask` | RAG 질의응답 `{question}` → `{answer, sources, grounded}` |
| POST | `/api/agent/run` | Agent 실행 `{request, draft?, post_id?}` |

오류는 `{"error": "사유"}` JSON(400 검증 실패, 404 없음, 502 AI 호출 실패)으로 반환합니다.

## 6. 데이터 구조

- `posts(id, title, body, author, tags(JSON 문자열), created_at)`
- `comments(id, post_id → posts.id ON DELETE CASCADE, author, body, created_at)`
- `rag_chunks(id, post_id → posts.id, title, chunk_index, chunk_text, embedding BLOB, dim, doc_hash, UNIQUE(post_id, chunk_index))`
- 현재 인덱스: 게시글 34개 / chunk 35개 / 차원 [768]

## 7. RAG 구현 방식

1. **문서 변환**: 제목·작성자·태그·본문·댓글을 한 문서 텍스트로 합칩니다 (`rag.post_to_document`).
2. **Chunking**: 450자 + overlap 60자, 가능하면 줄바꿈/공백 경계에서 끊습니다. 모든 chunk에 `post_id, title, chunk_index, chunk_text`를 유지합니다.
3. **임베딩 저장**: 제목을 앞에 붙여 임베딩하고 SQLite에 저장합니다. 문서 해시가 같으면 다시 임베딩하지 않아 **중복 저장이 생기지 않고**, 글/댓글이 바뀌면 해당 글만 자동 갱신됩니다.
4. **검색**: 질문(`RETRIEVAL_QUERY`)과 chunk 간 코사인 유사도를 계산하고, 같은 글은 최고 점수 chunk 하나만 남겨 Top-4를 고릅니다.
5. **근거 부족 처리**: 최고 점수가 **0.72 미만**이면 LLM을 부르지 않고 `관련 게시글 근거가 부족합니다.`를 반환합니다. 통과하면 0.62 이상인 글을 함께 Context로 넘기고, 답변은 Context 안의 내용만 쓰도록 제한하며 출처(`post_id`, 제목, 유사도)를 함께 돌려줍니다. 임계치는 실측값(관련 질문 0.76+, 무관 질문 0.67 이하)으로 정했습니다.

## 8. MCP Tool 목록

| Tool | 설명 | 파라미터 |
|---|---|---|
| `search_posts` | 키워드/태그/기간으로 게시글을 검색한다. 하나 이상의 조건이 필요하다. | keyword, tag, date_from, date_to, limit |
| `get_post` | 게시글 ID로 본문과 댓글을 조회한다. | post_id |
| `summarize_thread` | 게시글과 댓글 전체를 요약한다. | post_id |
| `suggest_tags` | 제목/본문을 보고 기존 태그 위주로 태그를 추천한다. | title, body |
| `detect_duplicate` | 제목/본문이 기존 게시글과 비슷한지(중복 가능성) 판단하고 유사 글을 돌려준다. | title, body |
| `create_post_draft` | 주제와 메모로 새 게시글 초안(제목/본문/태그)을 만든다. 저장은 하지 않는다. | topic, notes |
| `ask_board` | 게시판 글을 근거로 질문에 답한다(RAG). 답변과 참고 게시글(출처)을 돌려준다. | question |

> **구성**: Tool 로직은 `mcp_tools.py`(스키마, 검증, 표준 오류, 로그)에 있고, 이를 **MCP 프로토콜(stdio)로 노출하는 서버가 `mcp_server.py`** 입니다. 서버는 Tool 로직을 새로 쓰지 않고 `mcp_tools.call_tool`을 그대로 호출합니다. 웹앱의 Agent는 같은 프로세스에서 `call_tool`을 직접 호출하고(MCP 서버를 거치지 않음), 외부 MCP 클라이언트(`mcp_client_test.py`, Claude Desktop 등)는 `mcp_server.py`를 통해 같은 Tool을 사용합니다.

모든 Tool은 `mcp_tools.call_tool(name, args)`로만 호출하며(MCP 서버도 이 함수를 거침) 공통 규격을 따릅니다.
- **입력값 검증**: 누락, 타입, 범위, 날짜 형식, 존재하지 않는 ID
- **표준 응답**: 성공 `{"ok": true, "result": ...}` / 실패 `{"ok": false, "error": "사유"}` (예외를 밖으로 던지지 않음)
- **호출 로그**: `logs/mcp_calls.log`에 JSON Lines로 시각·Tool 이름·인자·성공 여부·결과 요약 기록

## 9. Agent 처리 흐름 (`agent.py`, `POST /api/agent/run`)

1. LLM이 요청을 **5가지 유형**(`board_qa` 질문 답변, `duplicate_check` 중복 확인, `writing_assist` 글쓰기 보조, `thread_summary` 댓글/글 요약, `search` 글 검색)으로 분류하고 Tool을 한 단계씩 선택합니다.
2. 선택된 Tool을 실행하고 결과를 다음 판단에 넘깁니다 (최소 1회 Tool 호출).
3. 유형별 필수 Tool(예: `writing_assist` → `detect_duplicate`, `suggest_tags`)을 LLM이 빠뜨리면 보충 호출합니다.
4. 최종 응답을 만들고, 중복 여부·관련 글·추천 태그는 Tool 결과에서 그대로 가져와(LLM 환각 방지) 응답에 넣습니다.

제어 로직: **최대 5회** 반복 제한, 같은 Tool+인자 **반복 호출 차단**, Tool/LLM 실패 시 `failures`에 기록하고 최종 답변에 사유 반영, 응답에 `used_tools` 포함, 실행 과정은 `logs/agent_runs.log`에 저장합니다.

## 10. 통합 시나리오 실행 결과 (글쓰기 → AI로 점검)

입력한 글: 제목 `스레드랑 프로세스 뭐가 달라요` / 본문 `스레드는 메모리를 공유하고 프로세스는 독립적이라는데 정확한 차이와 문맥 교환 비용이 궁금합니다.`

1. **중복 가능성**: 높음 (최고 유사도 0.812)
2. **관련 게시글**: #1 프로세스와 스레드 차이가 정확히 뭔가요?, #2 [정리] 프로세스 vs 스레드 - 메모리 구조 관점에서, #3 문맥 교환(Context Switching) 비용은 왜 발생하나요?
3. **새 글 vs 댓글**: `comment` (대상 #1) — 이미 유사한 내용의 게시글이 존재하므로 새로운 글 대신 기존 글에 댓글로 참여하는 것이 좋습니다.
4. **개선된 제목**: 프로세스와 스레드의 차이 및 문맥 교환 비용 정리
5. **추천 태그**: 운영체제, 프로세스, 스레드, 문맥교환
6. **사용한 Tool**: suggest_tags, detect_duplicate

화면에서는 위 6가지가 모두 표시되고, **제목에 적용** 버튼과 **태그 클릭 추가**로 제안을 글에 반영한 뒤 저장할 수 있습니다(제목·태그 적용 동작은 브라우저에서 확인).

## 11. 테스트 질문 5개와 실제 실행 결과

`python test_agent.py` 실행 결과이며 전체 응답은 [`docs/agent_test_results.json`](docs/agent_test_results.json)에 있습니다.

### 질문 1. 게시판 질문 답변
- 요청: `프로세스와 스레드의 차이를 게시판 글 기준으로 알려줘`
- 분류: `board_qa` / 사용한 Tool: `ask_board` / 실패: 없음
- 관련 게시글: #1, #2, #9
- 실제 응답: 게시판 글(#1 '프로세스와 스레드 차이가 정확히 뭔가요?', #2 '[정리] 프로세스 vs 스레드 - 메모리 구조 관점에서' 등)을 참고해 설명해 드립니다. 프로세스는 독립된 주소 공간과 PCB를 가지며 하나가 죽어도 다른 프로세스에 영향을 주지 않습니다. 반면 스레드는 같은 프로세스 안에서 코드, 데…

### 질문 2. 중복 글 확인
- 요청: `'문맥 교환 비용이 왜 생기나요?'라는 글을 올리려는데 이미 비슷한 글이 있어?`
- 분류: `duplicate_check` / 사용한 Tool: `detect_duplicate` / 실패: 없음
- 관련 게시글: #3, #4
- 실제 응답: 작성하시려는 내용과 유사한 제목인 #3 '문맥 교환(Context Switching) 비용은 왜 발생하나요?'와 #4 '문맥 교환이 너무 잦으면 생기는 문제 (스레드 수 튜닝 회고)' 게시글이 이미 존재합니다. 유사도 점수가 최고 0.744로 아주 높지는 않지만, 문맥 교환 비용의 원리에 대해 다루고 있…

### 질문 3. 글쓰기 보조(통합 시나리오)
- 요청: `작성 중인 글을 점검해줘 (draft 제목: 스레드랑 프로세스 뭐가 달라요)`
- 분류: `writing_assist` / 사용한 Tool: `suggest_tags, detect_duplicate` / 실패: 없음
- 관련 게시글: #1, #2, #3
- 실제 응답: 작성하신 글은 운영체제의 핵심 개념인 프로세스와 스레드의 차이 및 문맥 교환 비용을 다루고 있어 유익합니다. 다만, 유사한 주제로 이미 등록된 게시글들이 존재합니다. 구체적으로 #1 '프로세스와 스레드 차이가 정확히 뭔가요?', #2 '[정리] 프로세스 vs 스레드 - 메모리 구조 관점에서', #3 '문…

### 질문 4. 댓글/게시글 요약
- 요청: `이 글과 댓글을 요약해줘 (post_id=3)`
- 분류: `thread_summary` / 사용한 Tool: `summarize_thread` / 실패: 없음
- 관련 게시글: 없음
- 실제 응답: #3 '문맥 교환(Context Switching) 비용은 왜 발생하나요?' 게시글에서는 레지스터 저장, 커널 모드 진입, 스케줄러 실행 등의 직접 비용과 캐시 오염 및 TLB 플러시 같은 간접 비용으로 인해 문맥 교환 비용이 발생한다고 설명합니다. 특히 스레드 간 전환은 프로세스 간 전환과 달리 페이지…

### 질문 5. 게시판에 없는 주제
- 요청: `파스타 맛있게 만드는 법 알려줘`
- 분류: `board_qa` / 사용한 Tool: `ask_board` / 실패: 없음
- 관련 게시글: 없음
- 실제 응답: 요청하신 파스타 맛있게 만드는 법과 관련된 기존 게시글 근거가 부족하여 정확한 정보를 안내해 드리기 어렵습니다. 대신 파스타 레시피나 조리 팁과 관련된 새로운 글을 작성해 다른 사용자들과 공유해 보시는 것은 어떨까요? 나만의 특별한 파스타 비법이 있다면 새 글 작성을 통해 유용한 정보를 나누어 주세요.

## 12. 구현하며 배운 점

- **임계치는 감으로 정하면 안 된다**: 관련 질문 0.76 이상, 무관 질문 0.67 이하라는 실측값을 보고 0.72로 정했습니다. 처음에는 두 번째 이후 결과도 같은 임계치로 걸렀더니 복합 질문("왜 생기고 어떻게 줄여?")에서 근거가 있는데도 "근거 부족"이 나와서, 최고 점수만 임계치로 보고 나머지는 보조 하한(0.62)으로 완화했습니다.
- **프롬프트가 너무 엄격하면 전부 거절한다**: "근거 없으면 거절"만 쓰면 질문의 일부만 근거가 있을 때도 통째로 거절했습니다. 근거 있는 부분만 답하고 없는 부분은 "확인되지 않음"이라고 쓰게 바꿨습니다.
- **LLM 출력을 그대로 믿지 않기**: 요약 답변이 Tool 결과에 없는 글 제목을 지어낸 적이 있어서 Tool 결과에 제목을 포함시켰고, 중복 여부·관련 글·태그는 LLM이 아니라 Tool 결과에서 직접 채웠습니다.
- **모델/쿼터는 변한다**: 처음 쓰려던 `gemini-2.5-flash`가 신규 사용자에게 막혀 있어서 호출 전에 모델 목록과 실제 호출로 확인했고, 무료 티어의 분당 한도(429)에는 서버가 알려 주는 대기 시간만큼 기다리는 재시도를 넣었습니다.
- **검증 환경 문제**: Windows Git Bash의 curl은 한글 JSON을 UTF-8로 보내지 못해 Python 클라이언트로 검증했고, 긴 경로에서는 `git clone`이 `Filename too long`으로 실패했습니다.

## 13. 한계점과 개선 아이디어

- 임계치(0.72/0.78)는 게시글 약 34개 규모에서 맞춘 값입니다. 데이터가 늘면 다시 보정하거나 reranker를 붙여야 합니다. 거의 같은 제목도 유사도 0.80 정도라 중복 판정 여유가 크지 않습니다.
- 검색이 전체 chunk를 메모리에 올려 brute-force로 계산합니다. 수천 개 이상이면 벡터 DB(Chroma 등)나 ANN 인덱스가 필요합니다.
- 글/댓글 저장 시 임베딩 갱신이 요청 안에서 동기로 실행됩니다. 실패해도 글 저장은 성공 처리하지만, 큐/백그라운드 작업으로 분리하는 편이 좋습니다.
- Agent 한 번에 LLM을 3~5회 호출해서 응답에 10~30초가 걸리고, 무료 티어 분당 한도에 걸릴 수 있습니다. 분류와 첫 Tool 선택을 합치거나 결과를 캐시하면 줄일 수 있습니다.
- 게시글 본문이 그대로 프롬프트에 들어가므로 프롬프트 주입(글 안에 숨긴 지시문)에 취약합니다. 입력 정제와 출력 검증이 더 필요합니다.
- 인증이 없어 누구나 임의 작성자로 글을 쓸 수 있고, 중복 판정은 의미 유사도일 뿐 같은 글이라는 보장은 아닙니다.
