from langchain_core.documents import Document
from app.agent.travel.services import vector_store as module


class FakeStore:
    def __init__(self):
        self.deleted = []
        self.added = []
        self.existing = {'ids': ['old-chunk'], 'metadatas': [{'content_hash': 'old-md5'}]}
    def get(self, **kwargs): return self.existing
    def delete(self, **kwargs): self.deleted.append(kwargs)
    def add_documents(self, docs, **kwargs): self.added.extend(docs)


def test_changed_rag_file_replaces_only_its_own_chunks(monkeypatch, tmp_path):
    source = tmp_path / "guide.txt"
    source.write_text("###杭州\n西湖攻略", encoding="utf-8")
    service = module.VectorStoreService.__new__(module.VectorStoreService)
    service.vector_store = FakeStore()
    service.spiter = None
    saved = []
    monkeypatch.setattr(module, "get_abs_path", lambda _: str(tmp_path))
    monkeypatch.setattr(module, "listdir_with_allowed_type", lambda *_: (str(source),))
    monkeypatch.setattr(module, "get_file_md5_hex", lambda _: "new-md5")
    monkeypatch.setattr(module, "txt_loader_by_city", lambda _: [Document(page_content="杭州 西湖")])
    monkeypatch.setattr(service, "_check_md5_hex", lambda _: False)
    monkeypatch.setattr(service, "_save_md5_hex", saved.append)
    service.load_document()
    assert service.vector_store.deleted == [{'ids': ['old-chunk']}]
    assert service.vector_store.added[0].metadata["source"] == str(source)
    assert service.vector_store.added[0].metadata['doc_id']
    assert service.vector_store.added[0].metadata['chunk_id']
    assert saved == ["new-md5"]


def test_unchanged_rag_file_is_skipped(monkeypatch, tmp_path):
    source = tmp_path / "guide.txt"
    source.write_text("unchanged", encoding="utf-8")
    service = module.VectorStoreService.__new__(module.VectorStoreService)
    service.vector_store = FakeStore()
    service.spiter = None
    monkeypatch.setattr(module, "get_abs_path", lambda _: str(tmp_path))
    monkeypatch.setattr(module, "listdir_with_allowed_type", lambda *_: (str(source),))
    monkeypatch.setattr(module, "get_file_md5_hex", lambda _: "same-md5")
    monkeypatch.setattr(service, "_check_md5_hex", lambda _: True)
    service.vector_store.existing = {'ids': ['unchanged'], 'metadatas': [{
        'content_hash': 'same-md5', 'chunk_id': 'unchanged', 'index_version': module.GUIDE_INDEX_VERSION,
    }]}
    service.load_document()
    assert not service.vector_store.deleted
    assert not service.vector_store.added


def test_embedding_failure_does_not_delete_old_chunks(monkeypatch, tmp_path):
    source = tmp_path / 'guide.txt'
    source.write_text('杭州：\n西湖', encoding='utf-8')
    service = module.VectorStoreService.__new__(module.VectorStoreService)
    service.vector_store = FakeStore()
    monkeypatch.setattr(module, 'get_abs_path', lambda _: str(tmp_path))
    monkeypatch.setattr(module, 'listdir_with_allowed_type', lambda *_: (str(source),))
    def fail(*args, **kwargs): raise RuntimeError('embedding offline')
    monkeypatch.setattr(service.vector_store, 'add_documents', fail)
    service.load_document()
    assert not service.vector_store.deleted


def test_legacy_city_guide_reindexes_with_same_document_id(monkeypatch, tmp_path):
    from app.agent.travel.services.document_ids import document_id

    source = tmp_path / "guide.txt"
    source.write_text("杭州：\n" + "西湖白堤适合散步。\n" * 40 + "\n杭州美食\n推荐西湖醋鱼。", encoding="utf-8")
    service = module.VectorStoreService.__new__(module.VectorStoreService)
    service.vector_store = FakeStore()
    version = module.get_file_md5_hex(str(source))
    service.vector_store.existing = {'ids': ['legacy'], 'metadatas': [
        {'content_hash': version, 'chunk_id': 'legacy'},
    ]}
    monkeypatch.setattr(module, "listdir_with_allowed_type", lambda *_: (str(source),))
    monkeypatch.setattr(service, "_save_md5_hex", lambda _: None)
    service.load_document()
    chunks = service.vector_store.added
    assert len(chunks) >= 3 and all(len(d.page_content) <= 200 for d in chunks)
    assert {d.metadata["doc_id"] for d in chunks} == {document_id(source, "杭州")}
    assert chunks[-1].metadata["title"] == "杭州美食"
    assert service.vector_store.deleted == [{'ids': ['legacy']}]
