"""统一混合检索管线：Vector + Keyword(SQLite FTS) + Rerank + HyDE

2026-11-28 补丁（不重建向量）：
  · 原 BM25 是「全量内存版」——首次 hybrid 会把 148 万块全拉进内存，
    实测一次检索 2 分钟，且失败后静默退化成 vector。
  · 改成调用 `rag_keyword.py serve`（SQLite FTS，毫秒级）作为关键词通道；
  · hybrid = vector 候选 + keyword 候选 → 去重 → rerank。

配置（环境变量）：
  KEYWORD_URL=http://host.docker.internal:8011   # 容器内访问宿主机
  KEYWORD_URL=""                                  # 关闭关键词通道，退回纯 vector
  KEYWORD_TIMEOUT=8                               # 关键词通道超时（秒）
  VECTOR_TIMEOUT=8                                # 向量检索超时（秒），0=不限制
  VECTOR_BREAK_SEC=300                            # 超时后熔断多久（秒）内不再试向量
  RERANK_MAX_CANDIDATES=16                        # 送进 reranker 的候选上限

2026-11-28 二次修正：
  · 超时 3s 太短 —— 服务端若走 qwen 抽词会 >3s，超时后静默返回 []，
    hybrid 就退化成纯 vector（这就是「仍然返回群聊」的原因之一）。默认改 8s。
  · page_content 改用服务端返回的 text（命中点附近的窗口），不再用 20 字 snippet。

2026-11-28 三次修正（实测 vector_ms = 78~80 秒）：
  · 分阶段计时证明 80s 全在向量检索（keyword 只有 10~30ms，rerank 13s）。
    中文向量本来就是近随机的，为了它等 80 秒毫无意义。
  · 给向量通道加「超时 + 熔断」：超过 VECTOR_TIMEOUT 就放弃这一路、只用关键词，
    并在 VECTOR_BREAK_SEC 内不再尝试（避免每问一次就卡 80 秒、线程越堆越多）。
  · method="vector" 单独调用时，向量被熔断会自动降级到关键词通道，不至于空手。
"""
import logging
import os
import time
from typing import List, Any, Optional, Dict

from langchain_core.documents import Document

from src.config.settings import Config
from src.core.bm25_retriever import BM25Retriever
from src.core.query_enhancer import QueryEnhancer
from src.core.reranker import rerank_documents
from src.core.vector_store import VectorStore

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

logger = logging.getLogger(__name__)

KEYWORD_URL = os.getenv("KEYWORD_URL", "http://host.docker.internal:8011").rstrip("/")
KEYWORD_TIMEOUT = float(os.getenv("KEYWORD_TIMEOUT", "8"))
VECTOR_TIMEOUT = float(os.getenv("VECTOR_TIMEOUT", "8"))
VECTOR_BREAK_SEC = float(os.getenv("VECTOR_BREAK_SEC", "300"))
RERANK_MAX_CANDIDATES = int(os.getenv("RERANK_MAX_CANDIDATES", "16"))

_VEC_POOL = None


def _vec_pool():
    """惰性创建向量检索线程池（超时控制用；超时后那个线程还在跑，靠熔断避免堆积）。"""
    global _VEC_POOL
    if _VEC_POOL is None:
        from concurrent.futures import ThreadPoolExecutor
        _VEC_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vec")
    return _VEC_POOL


class HybridRetriever:
    """混合检索器"""

    def __init__(self, vector_store: VectorStore, llm=None):
        self.vector_store = vector_store
        self.enhancer = QueryEnhancer()
        self.llm = llm
        self._chunks_cache: Optional[List[Any]] = None
        self._bm25_retriever: Optional[BM25Retriever] = None
        # 关键词通道的最近一次状态（会塞进 meta.keyword，接口里直接可见）
        self._kw_stat: Dict[str, Any] = {"enabled": bool(KEYWORD_URL),
                                         "url": KEYWORD_URL, "hits": 0}
        # 向量通道的最近一次状态 + 熔断截止时间
        self._vec_stat: Dict[str, Any] = {"ok": True, "degraded": False}
        self._vec_block_until: float = 0.0

    def _doc_key(self, doc: Any) -> str:
        meta = getattr(doc, "metadata", None) if hasattr(doc, "metadata") else (
            doc.get("metadata") if isinstance(doc, dict) else None
        )
        if isinstance(meta, dict):
            cid = meta.get("chunk_id") or meta.get("id")
            if cid:
                return str(cid)
        text = getattr(doc, "page_content", None) if hasattr(doc, "page_content") else (
            doc.get("page_content") if isinstance(doc, dict) else str(doc)
        )
        return (text or "").strip()[:200]

    # ---------------------------------------------------------------- 关键词通道
    def _keyword_search(self, query: str, k: int) -> List[Any]:
        """调 rag_keyword.py serve 的 SQLite FTS（毫秒级，不占内存）。"""
        if not KEYWORD_URL or requests is None:
            self._kw_stat = {"enabled": False, "url": KEYWORD_URL,
                             "hits": 0, "error": "KEYWORD_URL 未配置或 requests 不可用"}
            logger.warning("[KEYWORD] 关键词通道关闭（KEYWORD_URL=%r, requests=%s）",
                           KEYWORD_URL, requests is not None)
            return []
        try:
            r = requests.get(f"{KEYWORD_URL}/search",
                             params={"q": query, "top": max(10, int(k))},
                             timeout=KEYWORD_TIMEOUT)
            if r.status_code != 200:
                self._kw_stat = {"enabled": True, "url": KEYWORD_URL, "hits": 0,
                                 "error": f"HTTP {r.status_code}"}
                logger.warning("[KEYWORD] HTTP %s", r.status_code)
                return []
            data = r.json() or {}
            hits = data.get("hits") or []
            self._kw_stat = {"enabled": True, "url": KEYWORD_URL,
                             "ver": data.get("ver"), "keywords": data.get("keywords"),
                             "hits": len(hits), "ms": data.get("ms"), "error": None}
            # 0 条也按 warning 打：否则 INFO 被日志级别过滤掉就完全看不见
            log = logger.info if hits else logger.warning
            log("[KEYWORD] %s → kw=%s hits=%d (%sms)",
                query[:30], data.get("keywords"), len(hits), data.get("ms"))
        except Exception as e:
            self._kw_stat = {"enabled": True, "url": KEYWORD_URL, "hits": 0,
                             "error": f"{type(e).__name__}: {e}"}
            logger.warning("[KEYWORD] 关键词通道失败（忽略）: %s", e)
            return []
        out = []
        for h in hits:
            text = str(h.get("text") or h.get("snippet") or "").strip()
            if not text:
                continue
            out.append(Document(
                page_content=text,
                metadata={"source": str(h.get("path") or ""),
                          "chunk_id": "kw:" + str(h.get("path") or ""),
                          "snippet": str(h.get("snippet") or ""),
                          "kw_score": h.get("score"),
                          "retriever": "keyword"},
            ))
        return out

    # ---------------------------------------------------------------- 向量通道
    def _vector_raw(self, query: str, k: int, use_threshold: bool) -> List[Any]:
        similarity_threshold = getattr(Config, "SIMILARITY_THRESHOLD", None)
        if use_threshold and similarity_threshold is not None:
            try:
                pairs = self.vector_store.similarity_search_with_score_filter(
                    query, k=k, similarity_threshold=similarity_threshold
                )
                return [doc for doc, _ in pairs]
            except Exception:
                pass
        return self.vector_store.similarity_search(query, k=k)

    def _vector_search(self, query: str, k: int, use_threshold: bool = False) -> List[Any]:
        """带超时 + 熔断的向量检索：80 秒的等待不值得，超了就只用关键词。"""
        if VECTOR_TIMEOUT <= 0:
            return self._vector_raw(query, k, use_threshold)

        now = time.time()
        if now < self._vec_block_until:
            self._vec_stat = {"ok": False, "degraded": True,
                              "reason": "熔断中",
                              "resume_in_s": round(self._vec_block_until - now, 1)}
            return []

        from concurrent.futures import TimeoutError as FutureTimeout
        try:
            fut = _vec_pool().submit(self._vector_raw, query, k, use_threshold)
            docs = fut.result(timeout=VECTOR_TIMEOUT)
            self._vec_stat = {"ok": True, "degraded": False, "docs": len(docs)}
            return docs
        except FutureTimeout:
            self._vec_block_until = time.time() + VECTOR_BREAK_SEC
            self._vec_stat = {"ok": False, "degraded": True,
                              "reason": f"timeout>{VECTOR_TIMEOUT:g}s",
                              "block_s": VECTOR_BREAK_SEC}
            logger.warning("[VECTOR] 向量检索超时（>%gs），熔断 %gs，本次只用关键词通道",
                           VECTOR_TIMEOUT, VECTOR_BREAK_SEC)
            return []
        except Exception as e:
            self._vec_stat = {"ok": False, "degraded": False,
                              "error": f"{type(e).__name__}: {e}"}
            logger.warning("[VECTOR] 向量检索失败（忽略）: %s", e)
            return []

    # ---------------------------------------------------------------- 旧 BM25（禁用）
    def _get_all_chunks(self) -> List[Any]:
        return []

    def _get_bm25(self) -> Optional[BM25Retriever]:
        # 148 万块全量内存索引不可用（首查 2 分钟、内存吃满）
        return None

    def invalidate_cache(self):
        self._chunks_cache = None
        self._bm25_retriever = None

    def retrieve(
        self,
        query: str,
        k: Optional[int] = None,
        method: str = "hybrid",
        rerank: Optional[bool] = None,
        use_hyde: Optional[bool] = None,
        rewrite_query: Optional[bool] = None,
        candidate_k: Optional[int] = None,
    ) -> Dict[str, Any]:
        """执行检索并返回文档与元信息"""
        start = time.time()
        k = k or Config.TOP_K
        method = method or Config.DEFAULT_RETRIEVAL_METHOD
        rerank = Config.ENABLE_RERANK if rerank is None else rerank
        # 分阶段计时：延迟异常时必须能一眼看出卡在哪一段
        tm = {"enhance_ms": 0.0, "vector_ms": 0.0, "keyword_ms": 0.0, "rerank_ms": 0.0}
        self._timings = tm

        rewrite_query = Config.ENABLE_QUERY_REWRITE if rewrite_query is None else rewrite_query
        queries = [query]
        t = time.time()
        if use_hyde is not False and Config.ENABLE_HYDE:
            queries = self.enhancer.enhance_queries(query, llm=self.llm)
        elif rewrite_query:
            rewritten = self.enhancer.rewrite(query)
            if rewritten != query:
                queries = [rewritten, query]
        tm["enhance_ms"] = round((time.time() - t) * 1000, 1)

        all_candidates: List[Any] = []
        seen = set()

        cand_k = candidate_k or max(20, k * 3)

        for q in queries:
            batch = self._retrieve_single(q, k=cand_k, method=method)
            for doc in batch:
                key = self._doc_key(doc)
                if key and key not in seen:
                    seen.add(key)
                    all_candidates.append(doc)

        if rerank and all_candidates:
            t = time.time()
            # 候选太多 CPU 上 rerank 会拖到十几秒，只喂前 N 条
            feed = all_candidates[:max(1, RERANK_MAX_CANDIDATES)]
            try:
                # return_scores=True：把分数写回 metadata，接口里能直接看到排序依据
                pairs = rerank_documents(query, feed, top_k=k, return_scores=True)
                docs = []
                for doc, score in pairs:
                    try:
                        doc.metadata["relevance_score"] = round(float(score), 4)
                    except Exception:
                        pass
                    docs.append(doc)
                logger.info("[HYBRID] rerank ok: %d/%d → %d",
                            len(feed), len(all_candidates), len(docs))
            except Exception as e:
                logger.error("Rerank 失败，回退到混合排序: %s", e)
                docs = all_candidates[:k]
            tm["rerank_ms"] = round((time.time() - t) * 1000, 1)
        else:
            docs = all_candidates[:k]

        elapsed_ms = (time.time() - start) * 1000
        logger.info("[HYBRID] %s → %d 条 %.0fms | %s", query[:24], len(docs),
                    elapsed_ms, tm)
        return {
            "documents": docs,
            "meta": {
                "method": method,
                "rerank": rerank,
                "queries_used": queries,
                "candidate_count": len(all_candidates),
                "returned": len(docs),
                "keyword_url": KEYWORD_URL,
                "keyword": dict(self._kw_stat),   # 关键词通道状态（hits/keywords/error）
                "vector": dict(self._vec_stat),   # 向量通道状态（degraded/超时原因）
                "timings": dict(tm),              # 分阶段耗时（ms）
                "latency_ms": round(elapsed_ms, 2),
            },
        }

    def _retrieve_single(self, query: str, k: int, method: str) -> List[Any]:
        tm = getattr(self, "_timings", None) or {}

        def _vec(use_threshold: bool = False):
            t = time.time()
            try:
                return self._vector_search(query, k, use_threshold=use_threshold)
            finally:
                if tm:
                    tm["vector_ms"] = round(tm.get("vector_ms", 0) + (time.time() - t) * 1000, 1)

        def _kw():
            t = time.time()
            try:
                return self._keyword_search(query, k=k)
            finally:
                if tm:
                    tm["keyword_ms"] = round(tm.get("keyword_ms", 0) + (time.time() - t) * 1000, 1)

        if method == "vector":
            docs = _vec(use_threshold=True)
            if not docs:
                # 向量被熔断/超时 → 至少别空手而归
                logger.warning("[VECTOR] 向量无结果，降级到关键词通道")
                docs = _kw()
            return docs

        if method == "bm25":
            # 关键词通道（替代内存 BM25）
            return _kw()

        # hybrid：vector + keyword
        vec_docs = _vec()
        kw_docs = _kw()
        if not kw_docs:
            return vec_docs

        merged = []
        seen = set()
        # keyword 优先（精确词召回），再补 vector
        for doc in kw_docs + vec_docs:
            key = self._doc_key(doc)
            if key and key not in seen:
                seen.add(key)
                merged.append(doc)
        return merged
