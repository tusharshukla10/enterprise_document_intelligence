
import pymupdf
import math

from django.db import transaction

from .models import DocumentPage, DocumentChunk
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.conf import settings
from google import genai
from google.genai import types
import logging

MIN_SEMANTIC_SIMILARITY = 0.60

logger = logging.getLogger(__name__)




def extract_and_save_pages(document):

    # Check whether a PDF file is attached
    if not document.file:
        raise ValueError("This document has no PDF file.")

    # Read the PDF through Django's storage system
    with document.file.open("rb") as pdf_file:
        pdf_data = pdf_file.read()

    # Open the PDF from memory and extract text from every page
    with pymupdf.open(stream=pdf_data, filetype="pdf") as pdf:

        pages_data = []

        for page_number, page in enumerate(pdf, start=1):

            extracted_text = page.get_text("text")

            pages_data.append(
                DocumentPage(
                    document=document,
                    page_number=page_number,
                    extracted_text=extracted_text
                )
            )

    # Replace previously extracted pages
    with transaction.atomic():

        DocumentPage.objects.filter(
            document=document
        ).delete()

        DocumentPage.objects.bulk_create(pages_data)

    return len(pages_data)



def create_document_chunks(document):
    """Split extracted PDF page text into overlapping chunks."""

    chunk_size = 1000
    overlap = 150
    step = chunk_size - overlap

    pages = DocumentPage.objects.filter(
        document=document
    )

    chunks_to_create = []

    for page in pages:

        text = page.extracted_text.strip()

        if not text:
            continue

        chunk_index = 0

        for start in range(0, len(text), step):

            chunk_text = text[start:start + chunk_size].strip()

            if not chunk_text:
                continue

            chunks_to_create.append(
                DocumentChunk(
                    page=page,
                    chunk_index=chunk_index,
                    content=chunk_text
                )
            )

            chunk_index += 1

            if start + chunk_size >= len(text):
                break

    # Replace previously generated chunks
    with transaction.atomic():

        DocumentChunk.objects.filter(
            page__document=document
        ).delete()

        DocumentChunk.objects.bulk_create(chunks_to_create)

    # Generate embeddings for newly created chunks
    new_chunks = DocumentChunk.objects.filter(
        page__document=document,
        embedding__isnull=True
    )

    for chunk in new_chunks.iterator(chunk_size=20):

        try:
            embedding = generate_text_embedding(
                chunk.content,
                task_type="RETRIEVAL_DOCUMENT"
            )

            chunk.embedding = embedding

            chunk.save(update_fields=["embedding"])

        except Exception:
            logger.exception(
                "Embedding generation failed for Chunk ID %s",
                chunk.id
            )

    return len(chunks_to_create)




def search_relevant_chunks(document, question, limit=5):
    """Find relevant chunks using PostgreSQL full-text search."""

    search_query = SearchQuery(
        question,
        config='simple',
        search_type='websearch'
    )

    search_vector = SearchVector(
        'content',
        config='simple'
    )

    results = (
        DocumentChunk.objects
        .filter(page__document=document)
        .annotate(search_vector=search_vector)
        .filter(search_vector=search_query)
        .annotate(
            rank=SearchRank(search_vector, search_query)
        )
        .order_by('-rank')[:limit]
    )

    return results



def extract_search_keywords(question):
    """Convert a natural-language question into searchable keywords."""

    try:
        client = genai.Client(
            api_key=settings.GEMINI_API_KEY
        )

        prompt = f"""
        Convert the user's question into short search keywords
        suitable for searching inside a PDF document.

        Rules:
        1. Remove unnecessary words.
        2. Keep the important subject terms.
        3. Do not invent technologies, names, or facts.
        4. Return only keywords separated by OR.
        5. Do not explain your answer.

        Question:
        {question}
        """

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )

        keywords = response.text

        if keywords and keywords.strip():
            return keywords.strip()

        logger.warning("Gemini returned empty search keywords.")

        return question

    except Exception:
        logger.exception("Gemini keyword extraction failed.")

        # Continue searching with the original question
        return question


def answer_document_question(document, question, limit=5):
    """Answer questions using RAG and Gemini."""

    # Step 1: Extract search keywords
    keywords = extract_search_keywords(question)

    # Step 2: Retrieve relevant chunks
    relevant_chunks = search_relevant_chunks(
        document,
        keywords,
        limit=limit
    )

    # Step 3: Check whether relevant information exists
    if not relevant_chunks:
        return {
            "answer": "I couldn't find relevant information in this document.",
            "sources": []
        }

    # Step 4: Prepare document context and sources
    context_parts = []
    sources = []

    for chunk in relevant_chunks:
        context_parts.append(
            f"""
            Page Number: {chunk.page.page_number}
            Chunk Content:
            {chunk.content}
            """
        )

        source = {
            "document": document.title,
            "page": chunk.page.page_number
        }

        if source not in sources:
            sources.append(source)

    context = "\n\n".join(context_parts)

    # Step 5: Connect to Gemini
    client = genai.Client(
        api_key=settings.GEMINI_API_KEY
    )

    # Step 6: Generate the final answer
    
    prompt = f"""
    You are a professional AI assistant for an Enterprise
    Document Intelligence System.

    Your task is to answer the user's question using ONLY
    the information provided in the document context.

    STRICT RULES:

    1. Use simple, natural, professional English.
    2. Do not invent or assume any information.
    3. If information is unavailable, clearly say so.
    4. Avoid unnecessary technical symbols and special characters.
    5. Do not use LaTeX, mathematical notation, or programming
       syntax unless the document specifically requires it.
    6. Use clear headings when the answer has multiple sections.
    7. Use bullet points for lists.
    8. Use numbered lists for steps or rankings.
    9. Keep paragraphs short and readable.
    10. Preserve exact names, dates, numbers, and technical terms
        from the document.
    11. Do not include HTML tags.
    12. Do not add unnecessary introductions or conclusions.

    DOCUMENT CONTEXT:
    {context}

    USER QUESTION:
    {question}

    Provide a clear and well-structured answer:
    """


    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )

        if not response.text:
            raise ValueError("Gemini returned an empty response.")

        answer = response.text.strip()

    except Exception: #pylint: disable=broad-except
        logger.exception("Gemini answer generation failed.")

        answer = (
            "Sorry, I couldn't generate an answer right now. "
            "Please try again later."
        )

    # Step 7: Return answer and sources
    return {
        "answer": answer,
        "sources": sources
    }



def search_relevant_chunks_across_documents(user, question, limit=10):
    """Find relevant chunks using document content and metadata."""

    search_query = SearchQuery(
        question,
        config='simple',
        search_type='websearch'
    )

    search_vector = SearchVector(
        'content',
        'page__document__title',
        'page__document__description',
        config='simple'
    )

    results = (
        DocumentChunk.objects
        .filter(page__document__uploaded_by=user)
        .annotate(search_vector=search_vector)
        .filter(search_vector=search_query)
        .annotate(
            rank=SearchRank(search_vector, search_query)
        )
        .select_related(
            'page',
            'page__document'
        )
        .order_by('-rank')[:limit]
    )

    return results



def extract_universal_search_queries(question):
    """Separate multiple requests into independent search queries."""

    try:
        client = genai.Client(
            api_key=settings.GEMINI_API_KEY
        )

        prompt = f"""
        Break the user's message into separate information requests.

        Rules:
        1. Identify every distinct topic or request.
        2. Convert each request into short, useful search keywords.
        3. Keep important names, skills, and technical terms.
        4. Do not combine unrelated topics.
        5. Return one search query per line.
        6. Do not include numbering or explanations.

        User message:
        {question}
        """

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )

        if response.text and response.text.strip():
            queries = [
                line.strip().lstrip("-•0123456789. ")
                for line in response.text.splitlines()
                if line.strip()
            ]

            if queries:
                return queries

        return [question]

    except Exception:
        logger.exception(
            "Universal search query extraction failed."
        )
        return [question]




def answer_universal_question(user, question, limit=10):
    """Answer questions using hybrid retrieval across user PDFs."""

    # Step 1: Separate independent search requests
    search_queries = extract_universal_search_queries(question)

    # Step 2: Retrieve chunks using keyword and semantic search
    relevant_chunks = []
    seen_chunk_ids = set()

    for search_query in search_queries:

        # Keyword extraction
        keywords = extract_search_keywords(search_query)

        # A. Keyword search
        keyword_chunks = search_relevant_chunks_across_documents(
            user,
            keywords,
            limit=10
        )

        # B. Semantic search
        semantic_chunks = search_semantic_chunks_across_documents(
            user,
            search_query,
            limit=10
        )

        # C. Combine and rank results using Reciprocal Rank Fusion
        combined_chunks = reciprocal_rank_fusion(
            keyword_results=keyword_chunks,
            semantic_results=semantic_chunks,
            limit=15
        )

        for chunk, _, semantic_similarity in combined_chunks:
        # Keep keyword-only matches because they may contain
        # exact information even without a semantic score.
            if semantic_similarity is not None:
                if semantic_similarity < MIN_SEMANTIC_SIMILARITY:
                    continue

            if chunk.id not in seen_chunk_ids:
                relevant_chunks.append(chunk)
                seen_chunk_ids.add(chunk.id)

            if len(relevant_chunks) >= max(limit, 15):
                break
            
    # Step 3: Check whether relevant information exists
    if not relevant_chunks:
        return {
            "answer": (
                "I couldn't find relevant information in your "
                "uploaded documents. Try using different keywords "
                "or a more specific question."
            ),
            "sources": []
        }

    
    # Step 4: Prepare context and unique sources
    context_parts = []
    sources = []

    # Store unique document-page combinations
    source_ids = {}

    for chunk in relevant_chunks:

        document = chunk.page.document
        page_number = chunk.page.page_number

        # Identify a unique source using document ID and page number
        source_key = (document.id, page_number)

        if source_key not in source_ids:

            source_id = len(sources) + 1
            source_ids[source_key] = source_id

            sources.append({
                "source_id": source_id,
                "document_id": document.id,
                "document": document.title,
                "page": page_number
            })

        source_id = source_ids[source_key]

        context_parts.append(
            f"""
            [Source {source_id}]
            Document: {document.title}
            Page Number: {page_number}
            Content:
            {chunk.content}
            """
        )

    context = "\n\n".join(context_parts)


    # Step 5: Generate the answer using Gemini
    prompt = f"""
    You are a professional AI assistant for an Enterprise
    Document Intelligence System.

    Answer every part of the user's message using ONLY
    the provided document context.

    Rules:
    1. Identify and answer each distinct question separately.
    2. Do not ignore any question.
    3. Use simple, natural, professional English.
    4. Never invent information or document names.
    5. If information for one question is unavailable,
       clearly say so for that question only.
    6. Do not let missing information for one question
       prevent you from answering another question.
    7. Mention exact document titles when available.
    8. Combine information from multiple documents accurately.
    9. Use headings and bullet points when helpful.
    10. Do not include HTML tags or unnecessary LaTeX.
    11. Cite supporting sources using their exact source IDs,
        such as [Source 1] or [Source 2].
    12. Place citations immediately after the claims they support.
    13. Never create a source ID that is not present in the context.
    14. If a claim has no supporting source, do not present it as
        a fact from the uploaded documents.
    15. Use plain, readable English.
    16. Avoid unnecessary mathematical notation and Greek letters.
    17. Do not use raw LaTeX syntax.
    18. Write mathematical terms in words wherever possible.
    19. Use ordinary text for formulas when necessary.
    20. Avoid decorative Unicode symbols and unusual characters.
    21. Use simple headings, numbered lists, and bullet points.
    22. Keep technical explanations accurate and easy to read.

    SOURCE CITATION REQUIREMENT:
    Every factual statement based on the documents must include
    the corresponding source ID.

    DOCUMENT CONTEXT:
    {context}

    USER MESSAGE:
    {question}

    ANSWER:
    """

    try:
        client = genai.Client(
            api_key=settings.GEMINI_API_KEY
        )

        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt
        )

        if not response.text:
            raise ValueError("Gemini returned an empty response.")

        answer = response.text.strip()

    except Exception:
        logger.exception("Universal AI answer generation failed.")

        answer = (
            "Sorry, I couldn't generate an answer right now. "
            "Please try again later."
        )

    return {
        "answer": answer,
        "sources": sources
    }



def generate_text_embedding(text, task_type="RETRIEVAL_DOCUMENT"):
    """Generate a semantic embedding using Gemini."""

    client = genai.Client(
        api_key=settings.GEMINI_API_KEY
    )

    response = client.models.embed_content(
        model="gemini-embedding-001",
        contents=text,
        config=types.EmbedContentConfig(
            task_type=task_type,
            output_dimensionality=768
        )
    )

    return response.embeddings[0].values


def calculate_cosine_similarity(vector_a, vector_b):
    """Calculate cosine similarity between two embeddings."""

    dot_product = sum(
        a * b for a, b in zip(vector_a, vector_b)
    )

    magnitude_a = math.sqrt(sum(a * a for a in vector_a))
    magnitude_b = math.sqrt(sum(b * b for b in vector_b))

    if not magnitude_a or not magnitude_b:
        return 0.0

    return dot_product / (magnitude_a * magnitude_b)



def search_semantic_chunks_across_documents(
    user,
    question,
    limit=10
):
    """Find semantically similar chunks and return their similarity scores."""

    query_embedding = generate_text_embedding(
        question,
        task_type="RETRIEVAL_QUERY"
    )

    chunks = (
        DocumentChunk.objects
        .filter(
            page__document__uploaded_by=user,
            embedding__isnull=False
        )
        .select_related(
            'page',
            'page__document'
        )
    )

    results = []

    for chunk in chunks.iterator(chunk_size=100):

        similarity = calculate_cosine_similarity(
            query_embedding,
            chunk.embedding
        )

        results.append((chunk, similarity))

    results.sort(
        key=lambda item: item[1],
        reverse=True
    )

    return results[:limit]





def reciprocal_rank_fusion(
    keyword_results,
    semantic_results,
    limit=15,
    k=60
):
    """Combine keyword and semantic rankings using weighted RRF."""

    scores = {}
    chunks = {}
    similarities = {}

    # Give keyword search a weight of 1
    keyword_weight = 1

    # Give semantic search a weight of 2
    semantic_weight = 2

    # Process keyword search rankings
    for rank, chunk in enumerate(keyword_results, start=1):

        chunk_id = chunk.id

        scores[chunk_id] = scores.get(chunk_id, 0) + (
            keyword_weight / (k + rank)
        )

        chunks[chunk_id] = chunk

    # Process semantic search rankings
    for rank, (chunk, similarity) in enumerate(
        semantic_results,
        start=1
    ):

        chunk_id = chunk.id

        scores[chunk_id] = scores.get(chunk_id, 0) + (
            semantic_weight / (k + rank)
        )

        chunks[chunk_id] = chunk
        similarities[chunk_id] = similarity

    # Sort chunks using combined weighted RRF scores
    ranked_chunks = sorted(
        chunks.values(),
        key=lambda chunk: scores[chunk.id],
        reverse=True
    )

    return [
        (
            chunk,
            scores[chunk.id],
            similarities.get(chunk.id)
        )
        for chunk in ranked_chunks[:limit]
    ]
