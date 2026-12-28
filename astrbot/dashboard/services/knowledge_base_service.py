from __future__ import annotations

import asyncio
import shutil
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

import aiofiles

from astrbot.core import logger
from astrbot.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot.core.provider.provider import EmbeddingProvider, RerankProvider
from astrbot.core.utils.astrbot_path import get_astrbot_system_tmp_path
from astrbot.dashboard.schemas import KnowledgeBaseRequest
from astrbot.dashboard.utils import generate_tsne_visualization


def _parse_upload_params(source: Any) -> tuple[int, int, int, int, int]:
    def parse(name: str, default: int, minimum: int, maximum: int) -> int:
        raw = source.get(name, default) if hasattr(source, "get") else default
        if raw in (None, ""):
            raw = default
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise KnowledgeBaseServiceError(f"{name} must be an integer") from exc
        if value < minimum or value > maximum:
            raise KnowledgeBaseServiceError(
                f"{name} must be between {minimum} and {maximum}"
            )
        return value

    chunk_size = parse("chunk_size", 512, 128, 8192)
    chunk_overlap = parse("chunk_overlap", 50, 0, chunk_size - 1)
    batch_size = parse("batch_size", 32, 1, 1024)
    tasks_limit = parse("tasks_limit", 3, 1, 16)
    max_retries = parse("max_retries", 3, 0, 10)
    return chunk_size, chunk_overlap, batch_size, tasks_limit, max_retries


class KnowledgeBaseServiceError(Exception):
    pass


class KnowledgeBaseService:
    def __init__(self, core_lifecycle: AstrBotCoreLifecycle) -> None:
        self.core_lifecycle = core_lifecycle
        self.upload_progress: dict[str, dict[str, Any]] = {}
        self.upload_tasks: dict[str, dict[str, Any]] = {}
        self._background_tasks: set[asyncio.Task] = set()
        self._task_created_at: dict[str, float] = {}
        self._max_tracked_tasks = 500

    @staticmethod
    def _payload(data: object) -> dict[str, Any]:
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _canonical_kb_payload(data: object) -> dict[str, Any]:
        """Normalize knowledge base create/update payloads.

        Uses KnowledgeBaseRequest to handle the legacy ``name`` →
        ``kb_name`` migration while preserving operational fields
        like ``kb_id``.
        """
        raw = KnowledgeBaseService._payload(data)
        canonical = KnowledgeBaseRequest(**raw).canonical_payload()
        raw.update(canonical)
        return raw

    def get_kb_manager(self):
        return self.core_lifecycle.kb_manager

    def _task_created_at_map(self) -> dict[str, float]:
        created = getattr(self, "_task_created_at", None)
        if created is None:
            created = self._task_created_at = {}
        return created

    def init_task(self, task_id: str, status: str = "pending") -> None:
        self._task_created_at_map()[task_id] = time.monotonic()
        self._prune_terminal_tasks()
        self.upload_tasks[task_id] = {
            "status": status,
            "result": None,
            "error": None,
        }

    def _spawn_background_task(self, coro, task_id: str | None = None) -> asyncio.Task:
        """Track background upload tasks and bound terminal-state memory."""
        tasks = getattr(self, "_background_tasks", None)
        if tasks is None:
            tasks = self._background_tasks = set()
        # Deliberately avoid the ``name=`` kwarg so test harnesses that wrap
        # ``asyncio.create_task(coro)`` keep working.
        task = asyncio.create_task(coro)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

        def _finalize(done: asyncio.Task) -> None:
            try:
                done.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.error("Background knowledge base task failed: %s", exc)
            if (
                task_id is not None
                and task_id in self.upload_tasks
                and self.upload_tasks[task_id].get("status")
                not in {"completed", "failed"}
            ):
                self.set_task_result(
                    task_id, "failed", error="task terminated unexpectedly"
                )
            if task_id is not None:
                self._task_created_at_map().pop(task_id, None)

        task.add_done_callback(_finalize)
        return task

    def _prune_terminal_tasks(self, max_age: float = 3600.0) -> None:
        """Bound upload_tasks/upload_progress growth for terminal entries."""
        now = time.monotonic()
        created = self._task_created_at_map()
        max_tracked = getattr(self, "_max_tracked_tasks", 500)
        terminal = [
            task_id
            for task_id, info in self.upload_tasks.items()
            if info.get("status") in {"completed", "failed"}
            and (
                now - created.get(task_id, now) > max_age
                or len(self.upload_tasks) > max_tracked
            )
        ]
        overflow = len(self.upload_tasks) - max_tracked
        if overflow > 0 and not terminal:
            terminal = [
                task_id
                for task_id, info in self.upload_tasks.items()
                if info.get("status") in {"completed", "failed"}
            ][:overflow]
        for task_id in terminal:
            self.upload_tasks.pop(task_id, None)
            self.upload_progress.pop(task_id, None)
            created.pop(task_id, None)

    def set_task_result(
        self,
        task_id: str,
        status: str,
        result: Any = None,
        error: str | None = None,
    ) -> None:
        self.upload_tasks[task_id] = {
            "status": status,
            "result": result,
            "error": error,
        }
        if status in {"completed", "failed"}:
            self.upload_progress.pop(task_id, None)
        elif task_id in self.upload_progress:
            self.upload_progress[task_id]["status"] = status

    def update_progress(
        self,
        task_id: str,
        *,
        status: str | None = None,
        file_index: int | None = None,
        file_name: str | None = None,
        stage: str | None = None,
        current: int | None = None,
        total: int | None = None,
    ) -> None:
        if task_id not in self.upload_progress:
            return
        progress = self.upload_progress[task_id]
        if status is not None:
            progress["status"] = status
        if file_index is not None:
            progress["file_index"] = file_index
        if file_name is not None:
            progress["file_name"] = file_name
        if stage is not None:
            progress["stage"] = stage
        if current is not None:
            progress["current"] = current
        if total is not None:
            progress["total"] = total

    def make_progress_callback(self, task_id: str, file_idx: int, file_name: str):
        async def _callback(stage: str, current: int, total: int) -> None:
            self.update_progress(
                task_id,
                status="processing",
                file_index=file_idx,
                file_name=file_name,
                stage=stage,
                current=current,
                total=total,
            )

        return _callback

    @staticmethod
    def format_failed_doc_error(file_name: str, error: Exception) -> str:
        message = str(error).strip() or "上传失败：发生未知错误。"
        if message.startswith(file_name):
            return message
        return f"{file_name}: {message}"

    @staticmethod
    def _cleanup_staging_dir(staging_dir: Path) -> None:
        """Remove a knowledge base upload staging directory.

        Args:
            staging_dir: Task-specific system temporary directory to remove.
        """
        try:
            shutil.rmtree(staging_dir)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning(f"Failed to clean upload staging directory: {exc}")

    async def background_upload_task(
        self,
        task_id: str,
        kb_helper,
        files_to_upload: list[dict[str, Any]],
        staging_dir: Path,
        chunk_size: int,
        chunk_overlap: int,
        batch_size: int,
        tasks_limit: int,
        max_retries: int,
    ) -> None:
        """Process staged knowledge base files one at a time.

        Args:
            task_id: Identifier used to report upload progress and results.
            kb_helper: Knowledge base helper that parses and stores documents.
            files_to_upload: Metadata and temporary paths for staged files.
            staging_dir: Task-specific system temporary directory.
            chunk_size: Maximum size of each generated document chunk.
            chunk_overlap: Number of overlapping characters between chunks.
            batch_size: Number of chunks sent in each embedding batch.
            tasks_limit: Maximum number of concurrent embedding tasks.
            max_retries: Maximum retries for embedding operations.
        """
        try:
            self.init_task(task_id, status="processing")
            self.upload_progress[task_id] = {
                "status": "processing",
                "file_index": 0,
                "file_total": len(files_to_upload),
                "stage": "waiting",
                "current": 0,
                "total": 100,
            }

            uploaded_docs = []
            failed_docs = []

            for file_idx, file_info in enumerate(files_to_upload):
                file_content = None
                try:
                    temp_file_path = Path(file_info["temp_file_path"])
                    async with aiofiles.open(temp_file_path, "rb") as file_obj:
                        file_content = await file_obj.read()
                    self.update_progress(
                        task_id,
                        status="processing",
                        file_index=file_idx,
                        file_name=file_info["file_name"],
                        stage="parsing",
                        current=0,
                        total=100,
                    )
                    progress_callback = self.make_progress_callback(
                        task_id, file_idx, file_info["file_name"]
                    )
                    doc = await kb_helper.upload_document(
                        file_name=file_info["file_name"],
                        file_content=file_content,
                        file_type=file_info["file_type"],
                        chunk_size=chunk_size,
                        chunk_overlap=chunk_overlap,
                        batch_size=batch_size,
                        tasks_limit=tasks_limit,
                        max_retries=max_retries,
                        progress_callback=progress_callback,
                    )
                    uploaded_docs.append(doc.model_dump())
                except Exception as exc:
                    logger.error(f"上传文档 {file_info['file_name']} 失败: {exc}")
                    failed_docs.append(
                        {
                            "file_name": file_info["file_name"],
                            "error": self.format_failed_doc_error(
                                file_info["file_name"], exc
                            ),
                        },
                    )
                finally:
                    # Release the current file before reading the next one.
                    file_content = None
                    Path(file_info["temp_file_path"]).unlink(missing_ok=True)

            self.set_task_result(
                task_id,
                "completed",
                result={
                    "task_id": task_id,
                    "uploaded": uploaded_docs,
                    "failed": failed_docs,
                    "total": len(files_to_upload),
                    "success_count": len(uploaded_docs),
                    "failed_count": len(failed_docs),
                },
            )
        except Exception as exc:
            logger.error(f"后台上传任务 {task_id} 失败: {exc}")
            logger.error(traceback.format_exc())
            self.set_task_result(task_id, "failed", error=str(exc))
        finally:
            self._cleanup_staging_dir(staging_dir)

    async def background_import_task(
        self,
        task_id: str,
        kb_helper,
        documents: list[dict[str, Any]],
        batch_size: int,
        tasks_limit: int,
        max_retries: int,
    ) -> None:
        try:
            self.init_task(task_id, status="processing")
            self.upload_progress[task_id] = {
                "status": "processing",
                "file_index": 0,
                "file_total": len(documents),
                "stage": "waiting",
                "current": 0,
                "total": 100,
            }

            uploaded_docs = []
            failed_docs = []

            for file_idx, doc_info in enumerate(documents):
                file_name = doc_info.get("file_name", f"imported_doc_{file_idx}")
                chunks = doc_info.get("chunks", [])

                try:
                    self.update_progress(
                        task_id,
                        status="processing",
                        file_index=file_idx,
                        file_name=file_name,
                        stage="importing",
                        current=0,
                        total=100,
                    )
                    progress_callback = self.make_progress_callback(
                        task_id, file_idx, file_name
                    )
                    doc = await kb_helper.upload_document(
                        file_name=file_name,
                        file_content=None,
                        file_type=doc_info.get("file_type")
                        or (
                            file_name.rsplit(".", 1)[-1].lower()
                            if "." in file_name
                            else "txt"
                        ),
                        batch_size=batch_size,
                        tasks_limit=tasks_limit,
                        max_retries=max_retries,
                        progress_callback=progress_callback,
                        pre_chunked_text=chunks,
                    )
                    uploaded_docs.append(doc.model_dump())
                except Exception as exc:
                    logger.error(f"导入文档 {file_name} 失败: {exc}")
                    failed_docs.append(
                        {
                            "file_name": file_name,
                            "error": self.format_failed_doc_error(file_name, exc),
                        },
                    )

            self.set_task_result(
                task_id,
                "completed",
                result={
                    "task_id": task_id,
                    "uploaded": uploaded_docs,
                    "failed": failed_docs,
                    "total": len(documents),
                    "success_count": len(uploaded_docs),
                    "failed_count": len(failed_docs),
                },
            )
        except Exception as exc:
            logger.error(f"后台导入任务 {task_id} 失败: {exc}")
            logger.error(traceback.format_exc())
            self.set_task_result(task_id, "failed", error=str(exc))

    async def list_kbs(self, *, page: int, page_size: int) -> dict[str, Any]:
        kb_manager = self.get_kb_manager()
        kbs = await kb_manager.list_kbs()
        total = len(kbs)

        # Clamp page and page_size to at least 1 before calculating offsets/slices.
        page = max(page, 1)
        page_size = max(page_size, 1)
        start = (page - 1) * page_size
        end = start + page_size
        paged_kbs = kbs[start:end]

        kb_list = []
        for kb in paged_kbs:
            kb_dict = kb.model_dump()
            kb_helper = await kb_manager.get_kb(kb.kb_id)
            if kb_helper and kb_helper.init_error:
                kb_dict["init_error"] = kb_helper.init_error
            kb_list.append(kb_dict)

        return {"items": kb_list, "page": page, "page_size": page_size, "total": total}

    async def list_kbs_from_dashboard_query(self, *, page, page_size) -> dict[str, Any]:
        return await self.list_kbs(
            page=self._to_int(page, 1),
            page_size=self._to_int(page_size, 20),
        )

    async def create_kb(self, data: object) -> tuple[dict[str, Any], str]:
        kb_manager = self.get_kb_manager()
        payload = self._canonical_kb_payload(data)
        kb_name = payload.get("kb_name")
        if not kb_name:
            raise KnowledgeBaseServiceError("知识库名称不能为空")

        embedding_provider_id = payload.get("embedding_provider_id")
        rerank_provider_id = payload.get("rerank_provider_id")

        if not embedding_provider_id:
            raise KnowledgeBaseServiceError("缺少参数 embedding_provider_id")
        provider = await kb_manager.provider_manager.get_provider_by_id(
            embedding_provider_id,
        )
        if not provider or not isinstance(provider, EmbeddingProvider):
            raise KnowledgeBaseServiceError(
                f"嵌入模型不存在或类型错误({type(provider)})"
            )
        try:
            vec = await provider.get_embedding("astrbot")
            if len(vec) != provider.get_dim():
                raise ValueError(
                    f"嵌入向量维度不匹配，实际是 {len(vec)}，然而配置是 {provider.get_dim()}",
                )
        except Exception as exc:
            raise KnowledgeBaseServiceError(f"测试嵌入模型失败: {exc!s}") from exc

        if rerank_provider_id:
            rerank_provider = await kb_manager.provider_manager.get_provider_by_id(
                rerank_provider_id,
            )
            if not isinstance(rerank_provider, RerankProvider):
                raise KnowledgeBaseServiceError("重排序模型不存在")
            try:
                result = await rerank_provider.rerank(
                    query="astrbot",
                    documents=["astrbot knowledge base"],
                )
                if not result:
                    raise ValueError("重排序模型返回结果异常")
            except Exception as exc:
                raise KnowledgeBaseServiceError(
                    f"测试重排序模型失败: {exc!s}，请检查平台日志输出。"
                ) from exc

        kb_helper = await kb_manager.create_kb(
            kb_name=kb_name,
            description=payload.get("description"),
            emoji=payload.get("emoji"),
            embedding_provider_id=embedding_provider_id,
            rerank_provider_id=rerank_provider_id,
            chunk_size=payload.get("chunk_size"),
            chunk_overlap=payload.get("chunk_overlap"),
            top_k_dense=payload.get("top_k_dense"),
            top_k_sparse=payload.get("top_k_sparse"),
            top_m_final=payload.get("top_m_final"),
        )
        return kb_helper.kb.model_dump(), "创建知识库成功"

    async def get_kb(self, kb_id: str | None) -> dict[str, Any]:
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        return kb_helper.kb.model_dump()

    async def get_kb_from_dashboard_query(self, kb_id: str | None) -> dict[str, Any]:
        return await self.get_kb(kb_id)

    async def update_kb(self, data: object) -> tuple[dict[str, Any], str]:
        payload = self._canonical_kb_payload(data)
        kb_id = payload.get("kb_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")

        update_keys = [
            "kb_name",
            "description",
            "emoji",
            "embedding_provider_id",
            "rerank_provider_id",
            "chunk_size",
            "chunk_overlap",
            "top_k_dense",
            "top_k_sparse",
            "top_m_final",
        ]
        provided_updates = {key: payload[key] for key in update_keys if key in payload}
        if not provided_updates:
            raise KnowledgeBaseServiceError("至少需要提供一个更新字段")

        current_kb = await self.get_kb_manager().get_kb(kb_id)
        if not current_kb:
            raise KnowledgeBaseServiceError("知识库不存在")
        kb_manager = self.get_kb_manager()
        if "embedding_provider_id" in provided_updates:
            emb_id = provided_updates.get("embedding_provider_id")
            emb_provider = (
                await kb_manager.provider_manager.get_provider_by_id(emb_id)
                if emb_id
                else None
            )
            if not emb_provider or not isinstance(emb_provider, EmbeddingProvider):
                raise KnowledgeBaseServiceError("嵌入模型不存在或类型错误")
        if "rerank_provider_id" in provided_updates:
            rr_id = provided_updates.get("rerank_provider_id")
            if rr_id:
                rr_provider = await kb_manager.provider_manager.get_provider_by_id(
                    rr_id
                )
                if not isinstance(rr_provider, RerankProvider):
                    raise KnowledgeBaseServiceError("重排序模型不存在")
        current = current_kb.kb
        update_data = {key: getattr(current, key, None) for key in update_keys}
        update_data.update(provided_updates)

        kb_helper = await self.get_kb_manager().update_kb(
            kb_id=kb_id,
            **update_data,
        )
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        return kb_helper.kb.model_dump(), "更新知识库成功"

    async def delete_kb(self, data: object) -> tuple[None, str]:
        payload = self._payload(data)
        kb_id = payload.get("kb_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        success = await self.get_kb_manager().delete_kb(kb_id)
        if not success:
            raise KnowledgeBaseServiceError("知识库不存在")
        return None, "删除知识库成功"

    async def get_kb_stats(self, kb_id: str | None) -> dict[str, Any]:
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        kb = kb_helper.kb
        return {
            "kb_id": kb.kb_id,
            "kb_name": kb.kb_name,
            "doc_count": kb.doc_count,
            "chunk_count": kb.chunk_count,
            "created_at": kb.created_at.isoformat(),
            "updated_at": kb.updated_at.isoformat(),
        }

    async def get_kb_stats_from_dashboard_query(
        self,
        kb_id: str | None,
    ) -> dict[str, Any]:
        return await self.get_kb_stats(kb_id)

    async def list_documents(
        self,
        *,
        kb_id: str | None,
        page: int,
        page_size: int,
        search: str | None = None,
    ) -> dict[str, Any]:
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")

        if search is not None:
            search = search.strip()
            if not search:
                search = None

        page = max(page, 1)
        page_size = max(page_size, 1)
        offset = (page - 1) * page_size
        doc_list = await kb_helper.list_documents(
            offset=offset,
            limit=page_size,
            search=search,
        )
        total = await kb_helper.count_documents(search=search)
        return {
            "items": [doc.model_dump() for doc in doc_list],
            "page": page,
            "page_size": page_size,
            "total": total,
        }

    async def list_documents_from_dashboard_query(
        self,
        *,
        kb_id: str | None,
        page,
        page_size,
        search: str | None = None,
    ) -> dict[str, Any]:
        return await self.list_documents(
            kb_id=kb_id,
            page=self._to_int(page, 1),
            page_size=self._to_int(page_size, 100),
            search=search,
        )

    async def upload_document(
        self,
        *,
        content_type: str | None,
        form_data,
        files,
    ) -> dict[str, Any]:
        if content_type and "multipart/form-data" not in content_type:
            raise KnowledgeBaseServiceError("Content-Type 须为 multipart/form-data")

        kb_id = form_data.get("kb_id")
        (
            chunk_size,
            chunk_overlap,
            batch_size,
            tasks_limit,
            max_retries,
        ) = _parse_upload_params(form_data)
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")

        file_list = []
        for key in files.keys():
            if key == "file" or key.startswith("file") or key == "files[]":
                file_list.extend(files.getlist(key))
        if not file_list:
            raise KnowledgeBaseServiceError("缺少文件")

        task_id = str(uuid.uuid4())
        system_temp_root = Path(get_astrbot_system_tmp_path())
        system_temp_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        staging_dir = system_temp_root / f"kb_upload_{task_id}"
        staging_dir.mkdir(mode=0o700)
        files_to_upload = []
        try:
            for file in file_list:
                file_name = Path(
                    str(file.filename or "document").replace("\\", "/")
                ).name
                if file_name in {"", ".", ".."}:
                    file_name = "document"
                temp_file_path = staging_dir / f"{uuid.uuid4()}_{file_name}"
                file_type = (
                    file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
                )
                files_to_upload.append(
                    {
                        "file_name": file_name,
                        "temp_file_path": temp_file_path,
                        "file_type": file_type,
                    },
                )
                await file.save(temp_file_path)
        except Exception:
            self._cleanup_staging_dir(staging_dir)
            raise

        try:
            kb_helper = await self.get_kb_manager().get_kb(kb_id)
            if not kb_helper:
                raise KnowledgeBaseServiceError("知识库不存在")
        except Exception:
            self._cleanup_staging_dir(staging_dir)
            raise

        try:
            self.init_task(task_id, status="pending")
            self._spawn_background_task(
                self.background_upload_task(
                    task_id=task_id,
                    kb_helper=kb_helper,
                    files_to_upload=files_to_upload,
                    staging_dir=staging_dir,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                    batch_size=batch_size,
                    tasks_limit=tasks_limit,
                    max_retries=max_retries,
                ),
                task_id=task_id,
            )
        except Exception:
            self._cleanup_staging_dir(staging_dir)
            raise
        return {
            "task_id": task_id,
            "file_count": len(files_to_upload),
            "message": "task created, processing in background",
        }

    @staticmethod
    def validate_import_request(data: dict[str, Any]):
        kb_id = data.get("kb_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")

        documents = data.get("documents")
        if not documents or not isinstance(documents, list):
            raise KnowledgeBaseServiceError("缺少参数 documents 或格式错误")

        for doc in documents:
            if (
                not isinstance(doc, dict)
                or "file_name" not in doc
                or "chunks" not in doc
            ):
                raise KnowledgeBaseServiceError(
                    "文档格式错误，必须包含 file_name 和 chunks"
                )
            if not isinstance(doc["chunks"], list):
                raise KnowledgeBaseServiceError("chunks 必须是列表")
            if not all(
                isinstance(chunk, str) and chunk.strip() for chunk in doc["chunks"]
            ):
                raise KnowledgeBaseServiceError("chunks 必须是非空字符串列表")

        return (
            kb_id,
            documents,
            data.get("batch_size", 32),
            data.get("tasks_limit", 3),
            data.get("max_retries", 3),
        )

    async def import_documents(self, data: object) -> dict[str, Any]:
        payload = self._payload(data)
        kb_id, documents, batch_size, tasks_limit, max_retries = (
            self.validate_import_request(payload)
        )

        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")

        task_id = str(uuid.uuid4())
        self.init_task(task_id, status="pending")
        self._spawn_background_task(
            self.background_import_task(
                task_id=task_id,
                kb_helper=kb_helper,
                documents=documents,
                batch_size=batch_size,
                tasks_limit=tasks_limit,
                max_retries=max_retries,
            ),
            task_id=task_id,
        )
        return {
            "task_id": task_id,
            "doc_count": len(documents),
            "message": "import task created, processing in background",
        }

    def get_upload_progress(self, task_id: str | None) -> dict[str, Any]:
        if not task_id:
            raise KnowledgeBaseServiceError("缺少参数 task_id")
        if task_id not in self.upload_tasks:
            raise KnowledgeBaseServiceError("找不到该任务")

        task_info = self.upload_tasks[task_id]
        status = task_info["status"]
        response_data = {
            "task_id": task_id,
            "status": status,
        }
        if status == "processing" and task_id in self.upload_progress:
            response_data["progress"] = self.upload_progress[task_id]
        if status == "completed":
            response_data["result"] = task_info["result"]
        if status == "failed":
            response_data["error"] = task_info["error"]
        return response_data

    def get_upload_progress_from_dashboard_query(
        self,
        task_id: str | None,
    ) -> dict[str, Any]:
        return self.get_upload_progress(task_id)

    async def get_document(
        self,
        *,
        kb_id: str | None,
        doc_id: str | None,
    ) -> dict[str, Any]:
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        if not doc_id:
            raise KnowledgeBaseServiceError("缺少参数 doc_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        doc = await kb_helper.get_document(doc_id)
        if not doc or getattr(doc, "kb_id", None) != kb_id:
            raise KnowledgeBaseServiceError("文档不存在")
        return doc.model_dump()

    async def get_document_from_dashboard_query(
        self,
        *,
        kb_id: str | None,
        doc_id: str | None,
    ) -> dict[str, Any]:
        return await self.get_document(kb_id=kb_id, doc_id=doc_id)

    async def delete_document(self, data: object) -> tuple[None, str]:
        payload = self._payload(data)
        kb_id = payload.get("kb_id")
        doc_id = payload.get("doc_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        if not doc_id:
            raise KnowledgeBaseServiceError("缺少参数 doc_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        doc = await kb_helper.get_document(doc_id)
        if not doc or getattr(doc, "kb_id", None) != kb_id:
            raise KnowledgeBaseServiceError("文档不存在")
        await kb_helper.delete_document(doc_id)
        return None, "删除文档成功"

    async def delete_chunk(self, data: object) -> tuple[None, str]:
        payload = self._payload(data)
        kb_id = payload.get("kb_id")
        chunk_id = payload.get("chunk_id")
        doc_id = payload.get("doc_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        if not chunk_id:
            raise KnowledgeBaseServiceError("缺少参数 chunk_id")
        if not doc_id:
            raise KnowledgeBaseServiceError("缺少参数 doc_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        doc = await kb_helper.get_document(doc_id)
        if not doc or getattr(doc, "kb_id", None) != kb_id:
            raise KnowledgeBaseServiceError("文档不存在")
        await kb_helper.delete_chunk(chunk_id, doc_id)
        return None, "删除文本块成功"

    async def list_chunks(
        self,
        *,
        kb_id: str | None,
        doc_id: str | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        if not doc_id:
            raise KnowledgeBaseServiceError("缺少参数 doc_id")
        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")
        doc = await kb_helper.get_document(doc_id)
        if not doc or getattr(doc, "kb_id", None) != kb_id:
            raise KnowledgeBaseServiceError("文档不存在")

        offset = (page - 1) * page_size
        return {
            "items": await kb_helper.get_chunks_by_doc_id(
                doc_id=doc_id,
                offset=offset,
                limit=page_size,
            ),
            "page": page,
            "page_size": page_size,
            "total": await kb_helper.get_chunk_count_by_doc_id(doc_id),
        }

    async def list_chunks_from_dashboard_query(
        self,
        *,
        kb_id: str | None,
        doc_id: str | None,
        page,
        page_size,
    ) -> dict[str, Any]:
        return await self.list_chunks(
            kb_id=kb_id,
            doc_id=doc_id,
            page=self._to_int(page, 1),
            page_size=self._to_int(page_size, 100),
        )

    async def retrieve(self, data: object) -> dict[str, Any]:
        payload = self._payload(data)
        query = payload.get("query")
        kb_names = payload.get("kb_names")
        kb_ids = payload.get("kb_ids")
        kb_id = payload.get("kb_id")
        debug = payload.get("debug", False) is True

        if not isinstance(query, str) or not query.strip():
            raise KnowledgeBaseServiceError("缺少参数 query")
        query = query.strip()[:2000]
        kb_manager = self.get_kb_manager()
        if kb_id and kb_ids:
            raise KnowledgeBaseServiceError("kb_id 与 kb_ids 不能同时传入")
        if kb_ids is not None:
            if not isinstance(kb_ids, list) or not kb_ids:
                raise KnowledgeBaseServiceError("缺少参数 kb_ids 或格式错误")
            kb_names = []
            for item in kb_ids:
                kb_helper = await kb_manager.get_kb(str(item))
                if kb_helper:
                    kb_names.append(kb_helper.kb.kb_name)
            if not kb_names:
                raise KnowledgeBaseServiceError("知识库不存在")
        if kb_id:
            kb_helper = await kb_manager.get_kb(str(kb_id))
            if not kb_helper:
                raise KnowledgeBaseServiceError("知识库不存在")
            kb_names = [kb_helper.kb.kb_name]
        if not isinstance(kb_names, list) or not kb_names:
            raise KnowledgeBaseServiceError("缺少参数 kb_ids 或格式错误")
        kb_names = [str(name).strip() for name in kb_names if str(name).strip()]
        if not kb_names:
            raise KnowledgeBaseServiceError("缺少参数 kb_ids 或格式错误")

        try:
            top_k = int(payload.get("top_k", 5))
        except (TypeError, ValueError):
            top_k = 5
        top_k = max(1, min(top_k, 50))
        config = self.core_lifecycle.astrbot_config
        threshold_raw = payload.get("threshold")
        threshold = None
        if threshold_raw is not None:
            try:
                threshold = float(threshold_raw)
            except (TypeError, ValueError) as exc:
                raise KnowledgeBaseServiceError("threshold 必须是数字") from exc
            threshold = max(0.0, min(1.0, threshold))
        rerank_raw = payload.get("rerank", True)
        enable_rerank = rerank_raw is not False
        results = await kb_manager.retrieve(
            query=query,
            kb_names=kb_names,
            top_k_fusion=config.get("kb_fusion_top_k", 20),
            top_m_final=top_k,
            dense_weight=config.get("kb_dense_weight", 0.9),
            enable_rerank=enable_rerank,
            score_threshold=threshold,
        )
        result_list = results["results"] if results else []
        response_data = {
            "results": result_list,
            "total": len(result_list),
            "query": query,
        }

        if debug:
            try:
                img_base64 = await generate_tsne_visualization(
                    query,
                    kb_names,
                    kb_manager,
                )
                if img_base64:
                    response_data["visualization"] = img_base64
            except Exception as exc:
                logger.error(f"生成 t-SNE 可视化失败: {exc}")
                logger.error(traceback.format_exc())
                response_data["visualization_error"] = str(exc)

        return response_data

    async def upload_document_from_url(self, data: object) -> dict[str, Any]:
        payload = self._payload(data)
        kb_id = payload.get("kb_id")
        if not kb_id:
            raise KnowledgeBaseServiceError("缺少参数 kb_id")
        raw_urls = payload.get("urls")
        if raw_urls is None:
            raw_urls = [payload.get("url")] if payload.get("url") else []
        if not isinstance(raw_urls, list) or not raw_urls:
            raise KnowledgeBaseServiceError("缺少参数 url 或 urls")
        if len(raw_urls) > 20:
            raise KnowledgeBaseServiceError("单次最多导入 20 个 URL")

        from astrbot.core.utils.security.url import (
            UnsafeURLError,
            validate_public_url,
        )

        urls: list[str] = []
        for raw in raw_urls:
            if not isinstance(raw, str):
                raise KnowledgeBaseServiceError("URL 必须是字符串")
            try:
                urls.append(
                    validate_public_url(raw, label="URL", strip_trailing_slash=True)
                )
            except UnsafeURLError as exc:
                raise KnowledgeBaseServiceError(
                    "URL 必须指向公网 http(s) 地址"
                ) from exc

        kb_helper = await self.get_kb_manager().get_kb(kb_id)
        if not kb_helper:
            raise KnowledgeBaseServiceError("知识库不存在")

        chunk_size, chunk_overlap, batch_size, tasks_limit, max_retries = (
            _parse_upload_params(payload)
        )
        task_ids: list[str] = []
        for url in urls:
            task_id = str(uuid.uuid4())
            task_ids.append(task_id)
            self.init_task(task_id, status="pending")
            self._spawn_background_task(
                self.background_upload_from_url_task(
                    task_id=task_id,
                    kb_helper=kb_helper,
                    url=url,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                    batch_size=batch_size,
                    tasks_limit=tasks_limit,
                    max_retries=max_retries,
                    enable_cleaning=payload.get("enable_cleaning", False),
                    cleaning_provider_id=payload.get("cleaning_provider_id"),
                ),
                task_id=task_id,
            )
        return {
            "task_id": task_ids[0],
            "task_ids": task_ids,
            "url": urls[0],
            "urls": urls,
            "message": "URL upload task created, processing in background",
        }

    async def background_upload_from_url_task(
        self,
        task_id: str,
        kb_helper,
        url: str,
        chunk_size: int,
        chunk_overlap: int,
        batch_size: int,
        tasks_limit: int,
        max_retries: int,
        enable_cleaning: bool,
        cleaning_provider_id: str | None,
    ) -> None:
        try:
            self.init_task(task_id, status="processing")
            self.upload_progress[task_id] = {
                "status": "processing",
                "file_index": 0,
                "file_total": 1,
                "file_name": f"URL: {url}",
                "stage": "extracting",
                "current": 0,
                "total": 100,
            }
            progress_callback = self.make_progress_callback(task_id, 0, f"URL: {url}")
            doc = await kb_helper.upload_from_url(
                url=url,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                batch_size=batch_size,
                tasks_limit=tasks_limit,
                max_retries=max_retries,
                progress_callback=progress_callback,
                enable_cleaning=enable_cleaning,
                cleaning_provider_id=cleaning_provider_id,
            )
            self.set_task_result(
                task_id,
                "completed",
                result={
                    "task_id": task_id,
                    "uploaded": [doc.model_dump()],
                    "failed": [],
                    "total": 1,
                    "success_count": 1,
                    "failed_count": 0,
                },
            )
        except Exception as exc:
            logger.error(f"后台上传URL任务 {task_id} 失败: {exc}")
            logger.error(traceback.format_exc())
            self.set_task_result(task_id, "failed", error=str(exc))

    @staticmethod
    def _to_int(value, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default


__all__ = ["KnowledgeBaseService", "KnowledgeBaseServiceError"]
