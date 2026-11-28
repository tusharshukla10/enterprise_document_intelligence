# Enterprise Document Intelligence System
# Enterprise Document Intelligence System (EDIS)

An AI-assisted document management and question-answering web application built with **Django**, **PostgreSQL**, and **`pgvector`**. Designed to help users find verified facts and cited PDF pages quickly instead of spending hours manually searching through long documents.

## Key Features
- **Document Library & Bulk Actions:** Upload, view, download, edit, search, sort, paginate, share selected PDFs via the Web Share API, and delete documents in bulk.
- **Document & PDF Content Search:** Filter by title/description or search across extracted PDF contents.
- **Per-Document & Universal AI Q&A:** Ask grounded questions on a single PDF or across your entire library with source page links and saved conversation history (`ChatHistory` and `UniversalChatHistory`).

## Tech Stack
- **Backend:** Python, Django
- **Database:** PostgreSQL with `pgvector`
- **Frontend:** HTML5, CSS3 (`Inter` typography), Vanilla JavaScript
