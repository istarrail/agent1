"""Identity shared by production indexing and evaluation annotations."""
from hashlib import sha256
from pathlib import Path


def document_id(source, title):
    return 'doc-' + sha256(f'{Path(source).name}:{title.strip()}'.encode()).hexdigest()[:24]


def identify_documents(documents, source):
    for index, doc in enumerate(documents):
        title = doc.page_content.splitlines()[0].strip().rstrip(':：')
        identity = document_id(source, title if str(source).endswith('.txt') else 'document')
        digest = sha256(doc.page_content.encode()).hexdigest()[:24]
        doc.metadata.update(source=str(source), doc_id=identity, chunk_id=f'{identity}-{index}-{digest}')
    return documents
