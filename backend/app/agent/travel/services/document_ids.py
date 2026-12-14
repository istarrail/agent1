"""Identity shared by production indexing and evaluation annotations."""
from hashlib import sha256
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter


GUIDE_INDEX_VERSION = 2


def document_id(source, title):
    return 'doc-' + sha256(f'{Path(source).name}:{title.strip()}'.encode()).hexdigest()[:24]


def identify_documents(documents, source):
    for index, doc in enumerate(documents):
        title = doc.page_content.splitlines()[0].strip().rstrip(':：')
        identity = document_id(source, doc.metadata.get('city', title) if str(source).endswith('.txt') else 'document')
        digest = sha256(doc.page_content.encode()).hexdigest()[:24]
        doc.metadata.update(source=str(source), doc_id=identity, chunk_id=f'{identity}-{index}-{digest}')
    return documents


def split_guide_documents(documents, source):
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=200, chunk_overlap=20, separators=["\n", "。", "；", "，", " ", ""],
    )
    chunks = []
    for doc in documents:
        if not doc.page_content.strip():
            continue
        if Path(source).suffix != ".txt":
            chunks.extend(splitter.split_documents([doc]))
            continue
        title, _, body = doc.page_content.strip().partition("\n")
        city = title.strip().rstrip(":：")
        for index, section in enumerate(body.strip().split("\n\n") if body.strip() else [title]):
            section = section.strip()
            if not section:
                continue
            heading, _, _ = section.partition("\n")
            heading = heading.strip() if index and len(heading.strip()) <= 40 else city
            for chunk in splitter.split_text(section):
                chunks.append(Document(
                    page_content=chunk, metadata={**doc.metadata, "city": city, "title": heading},
                ))
    return identify_documents(chunks, source)
