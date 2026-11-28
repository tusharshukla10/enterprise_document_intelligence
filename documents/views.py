""" This is the views.py file for the documents app.
It contains the view functions that handle requests and return responses for the documents app."""

import re
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db.models.functions import Lower
from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank
from django.db.models import Case, When, Value, IntegerField, Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from .services import ( extract_and_save_pages,
                        create_document_chunks,
                        answer_document_question,
                        answer_universal_question)
from .models import Document, DocumentPage, ChatHistory, UniversalChatHistory
from .forms import DocumentForm

@login_required
def home(request):

    """Display the home page with the total number of documents and a list of recent documents uploaded by the current user."""

    documents = Document.objects.filter( # pylint: disable=E1101
        uploaded_by=request.user
    ).order_by('-uploaded_at')

    total_documents = documents.count()

    recent_documents = documents[:5]

    context = {
        'total_documents': total_documents,
        'recent_documents': recent_documents,
    }

    return render(
        request,
        'documents/home.html',
        context
    )


@login_required
def upload_document(request):
    
    """Handle the upload of a new document by the current user. Extract text from the PDF and generate chunks for search."""

    if request.method == 'POST':
        form = DocumentForm(request.POST, request.FILES)

        if form.is_valid():
            document = form.save(commit=False)
            document.uploaded_by = request.user
            document.save()

            # Extract text from every PDF page
            extract_and_save_pages(document)

            # Generate chunks from extracted page text
            create_document_chunks(document)

            return redirect('document_list')

    else:
        form = DocumentForm()

    return render(request, 'documents/upload.html', {'form': form})

def generate_snippet(text, keywords, context_chars=100):

    """Generate a snippet of text surrounding the first occurrence of any of the keywords, with a specified number of context characters on each side."""

    # Allow both a string and a list of keywords
    if isinstance(keywords, str):
        keywords = [keywords]

    keywords = [word for word in keywords if word]

    text_lower = text.lower()

    positions = [
        text_lower.find(word.lower())
        for word in keywords
    ]

    positions = [pos for pos in positions if pos != -1]

    if not positions:
        return text[:200]

    # Find the earliest matching keyword
    position = min(positions)

    start = max(0, position - context_chars)

    end = min(
        len(text),
        position + 140
    )

    snippet = text[start:end].strip()

    if start > 0:
        snippet = "..." + snippet

    if end < len(text):
        snippet += "..."

    return snippet

def highlight_keyword(text, keywords):

    """Highlight all occurrences of the keywords in the given text using HTML <mark> tags."""

    if isinstance(keywords, str):
        keywords = [keywords]

    keywords = [word for word in keywords if word]

    if not keywords:
        return format_html("{}", text)

    # Match longer keywords first
    keywords = sorted(keywords, key=len, reverse=True)

    pattern = re.compile(
        "|".join(re.escape(word) for word in keywords),
        re.IGNORECASE
    )

    matches = list(pattern.finditer(text))

    if not matches:
        return format_html("{}", text)

    highlighted = format_html("")
    last_end = 0

    for match in matches:

        # Add text before the match
        highlighted = format_html(
            "{}{}",
            highlighted,
            text[last_end:match.start()]
        )

        # Highlight the matching keyword
        highlighted = format_html(
            "{}<mark>{}</mark>",
            highlighted,
            match.group()
        )

        last_end = match.end()

    # Add remaining text
    highlighted = format_html(
        "{}{}",
        highlighted,
        text[last_end:]
    )

    return highlighted


@login_required
def document_list(request):
    """Display the current user's uploaded documents with sorting and pagination."""

    query = request.GET.get('q', '').strip()

    documents_qs = Document.objects.filter(  # pylint: disable=E1101
        uploaded_by=request.user
    )
    if query:
            documents_qs = documents_qs.filter(
                Q(title__icontains=query) |
                Q(description__icontains=query)
            )
    

    sort_by = request.GET.get('sort', 'oldest').strip()
    if sort_by not in ['oldest', 'newest', 'Title(A-Z)', 'Title(Z-A)']:
        sort_by = 'oldest'

    if sort_by == 'oldest':
        documents_qs = documents_qs.order_by('uploaded_at', 'pk')
    elif sort_by == 'newest':
        documents_qs = documents_qs.order_by('-uploaded_at', '-pk')
    elif sort_by == 'Title(A-Z)':
        documents_qs = documents_qs.order_by(Lower('title'), 'pk')
    elif sort_by == 'Title(Z-A)':
        documents_qs = documents_qs.order_by(Lower('title').desc(), 'pk')
    
    total_count = documents_qs.count()
    selection_mode = request.GET.get('mode') == 'select'
    if selection_mode:
        page_obj = None
        documents = documents_qs
    else:
        paginator = Paginator(documents_qs, 6)
        page_number = request.GET.get('page')
        page_obj = paginator.get_page(page_number)
        documents = page_obj

    context = {
        'documents': documents,
        'page_obj': page_obj,
        'total_count': total_count,
        'sort_by': sort_by,
        'query': query,
        'selection_mode': selection_mode,
    }

    return render(request, 'documents/document_list.html', context)

@login_required
def document_search(request): # pylint: disable=too-many-locals,too-many-statements, too-many-branches
    """Search documents by title and description."""

    query = request.GET.get('q', '').strip()
    search_mode = request.GET.get('mode', 'all').strip()
    selected_document_id = request.GET.get('document', '').strip()
    sort_by = request.GET.get('sort', 'relevance').strip()

    if search_mode not in ['all', 'exact']:
        search_mode = 'all'

    if sort_by not in ['relevance', 'newest', 'oldest']:
        sort_by = 'relevance'

    from_date = request.GET.get('from_date', '')

    if 'to_date' in request.GET:
        to_date = request.GET.get('to_date', '').strip()
    else:
        to_date = timezone.localdate().isoformat()

    start_date = parse_date(from_date) if from_date else None
    end_date = parse_date(to_date) if to_date else None

    documents = Document.objects.filter( # pylint: disable=E1101
        uploaded_by=request.user
    ).order_by('-uploaded_at')

    document_results = Document.objects.none() # pylint: disable=E1101
    document_page_obj = None

    if query:

        document_results = documents

        if search_mode == 'exact':
            document_results = document_results.filter(
                Q(title__icontains=query) |
                Q(description__icontains=query)
            )

        else:
            query_terms = query.split()

            for term in query_terms:
                document_results = document_results.filter(
                    Q(title__icontains=term) |
                    Q(description__icontains=term)
                )

        # Filter by selected document
        if selected_document_id.isdigit():
            document_results = document_results.filter(
                id=int(selected_document_id)
            )
        else:
            selected_document_id = ''

        # Filter by upload date
        if start_date:
            document_results = document_results.filter(
                uploaded_at__gte=start_date
            )

        if end_date:
            document_results = document_results.filter(
                uploaded_at__lte=end_date
            )

        # Prioritize title matches
        document_results = document_results.annotate(
            metadata_match=Case(
                When(
                    title__icontains=query,
                    then=Value(2)
                ),
                When(
                    description__icontains=query,
                    then=Value(1)
                ),
                default=Value(0),
                output_field=IntegerField()
            )
        )

        # Sorting
        if sort_by == 'newest':
            document_results = document_results.order_by(
                '-uploaded_at',
                '-metadata_match',
                'pk'
            )

        elif sort_by == 'oldest':
            document_results = document_results.order_by(
                'uploaded_at',
                '-metadata_match',
                'pk'
            )

        else:
            document_results = document_results.order_by(
                '-metadata_match',
                '-uploaded_at',
                'pk'
            )

        # Pagination
        document_paginator = Paginator(document_results, 4)

        document_page_obj = document_paginator.get_page(
                request.GET.get('doc_page')
            )

    context = {
        'documents': documents,
        'document_results': document_results,
        'document_page_obj': document_page_obj,
        'query': query,
        'search_mode': search_mode,
        'selected_document_id': selected_document_id,
        'from_date': from_date,
        'to_date': to_date,
        'sort_by': sort_by,
    }

    return render(
        request,
        'documents/document_search.html',
        context
    )


@login_required
def pdf_content_search(request): # pylint: disable=too-many-locals, too-many-branches
    """Search inside extracted PDF page content."""

    query = request.GET.get('q', '').strip()
    search_mode = request.GET.get('mode', 'all').strip()
    selected_document_id = request.GET.get('document', '').strip()
    sort_by = request.GET.get('sort', 'relevance').strip()

    if search_mode not in ['all', 'exact']:
        search_mode = 'all'

    if sort_by not in ['relevance', 'newest', 'oldest']:
        sort_by = 'relevance'

    from_date = request.GET.get('from_date', '')

    if 'to_date' in request.GET:
        to_date = request.GET.get('to_date', '').strip()
    else:
        to_date = timezone.localdate().isoformat()

    start_date = parse_date(from_date) if from_date else None
    end_date = parse_date(to_date) if to_date else None

    documents = Document.objects.filter( # pylint: disable=E1101
        uploaded_by=request.user
    ).order_by('-uploaded_at')

    page_results = DocumentPage.objects.none() # pylint: disable=E1101 
    page_obj = None

    if query:

        # Prepare search terms and PostgreSQL search query
        if search_mode == 'exact':
            query_terms = [query]

            search_query = SearchQuery(
                query,
                search_type='phrase',
                config='simple'
            )

        else:
            query_terms = query.split()

            search_query = SearchQuery(
                query,
                search_type='plain',
                config='simple'
            )

        # PostgreSQL full-text search
        search_vector = SearchVector(
            'extracted_text',
            config='simple'
        )

        page_results = DocumentPage.objects.annotate( # pylint: disable=E1101
            search_vector=search_vector,
            exact_match=Case(
                When(
                    extracted_text__icontains=query,
                    then=Value(1)
                ),
                default=Value(0),
                output_field=IntegerField()
            ),
            search_rank=SearchRank(
                search_vector,
                search_query,
                cover_density=True
            )
        ).filter(
            search_vector=search_query,
            document__uploaded_by=request.user
        )

        # Filter by selected document
        if selected_document_id.isdigit():
            page_results = page_results.filter(
                document_id=int(selected_document_id)
            )
        else:
            selected_document_id = ''

        # Filter by upload date
        if start_date:
            page_results = page_results.filter(
                document__uploaded_at__gte=start_date
            )

        if end_date:
            page_results = page_results.filter(
                document__uploaded_at__lte=end_date
            )

        # Sorting
        if sort_by == 'newest':
            page_results = page_results.order_by(
                '-document__uploaded_at',
                '-exact_match',
                '-search_rank',
                'document_id',
                'page_number',
                'pk'
            )

        elif sort_by == 'oldest':
            page_results = page_results.order_by(
                'document__uploaded_at',
                '-exact_match',
                '-search_rank',
                'document_id',
                'page_number',
                'pk'
            )

        else:
            page_results = page_results.order_by(
                '-exact_match',
                '-search_rank',
                'document_id',
                'page_number',
                'pk'
            )

        # Pagination
        paginator = Paginator(page_results, 4)

        page_obj = paginator.get_page(
            request.GET.get('page')
        )

        # Generate snippets and highlights for current page only
        for page in page_obj.object_list:

            page.snippet = generate_snippet(
                page.extracted_text,
                query_terms
            )

            page.highlighted_snippet = highlight_keyword(
                page.snippet,
                query_terms
            )

    context = {
        'documents': documents,
        'page_results': page_results,
        'page_obj': page_obj,
        'query': query,
        'search_mode': search_mode,
        'selected_document_id': selected_document_id,
        'from_date': from_date,
        'to_date': to_date,
        'sort_by': sort_by,
    }

    return render(
        request,
        'documents/pdf_content_search.html',
        context
    )



@login_required
@require_POST
def document_delete(request, document_id):
    """Delete a document belonging to the current user."""

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    document.delete()

    return redirect('document_list')

@login_required
def view_document(request, document_id):

    """View a document's PDF file in the browser."""

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    return FileResponse(
        document.file.open('rb'),
        content_type='application/pdf'
    )

@login_required
def download_document(request, document_id):

    """Download a document belonging to the current user."""

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    return FileResponse(
        document.file.open('rb'),
        as_attachment=True,
        filename=document.file.name.split('/')[-1]
    )

# EDIT DOCUMENT


@login_required
def edit_document(request, document_id):

    """Edit document metadata and optionally replace its PDF."""

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    if request.method == 'POST':

        form = DocumentForm(
            request.POST,
            request.FILES,
            instance=document
        )

        if form.is_valid():

            file_changed = 'file' in form.changed_data

            updated_document = form.save()

            # Reprocess PDF if the file was replaced
            if file_changed:

                extract_and_save_pages(updated_document)

                create_document_chunks(updated_document)

            return redirect('document_list')

    else:
        form = DocumentForm(instance=document)

    return render(
        request,
        'documents/edit.html',
        {
            'form': form,
            'document': document
        }
    )


def get_matching_snippet(text, keyword, context_chars=100):

    """Return a snippet of text surrounding the first occurrence of the keyword, with a specified number of context characters on each side."""

    text_lower = text.lower()
    keyword_lower = keyword.lower()

    match_position = text_lower.find(keyword_lower)

    if match_position == -1:
        return text[:200]

    start = max(0, match_position - context_chars)

    end = min(
        len(text),
        match_position + len(keyword) + context_chars
    )

    snippet = text[start:end].strip()

    if start > 0:
        snippet = "..." + snippet

    if end < len(text):
        snippet += "..."

    return snippet


@login_required
@require_POST
def bulk_document_delete(request):
    """Delete multiple documents belonging to the current user."""

    selected_ids = request.POST.getlist('document_ids')

    # Accept only valid integer IDs
    valid_ids = []

    for document_id in selected_ids:
        try:
            valid_ids.append(int(document_id))
        except (TypeError, ValueError):
            continue

    # Restrict deletion to the logged-in user's documents
    documents = Document.objects.filter( # pylint: disable=E1101
        id__in=valid_ids,
        uploaded_by=request.user
    )

    # Delete selected documents
    for document in documents:
        document.delete()

    return redirect('document_list')


@login_required
def ask_document(request, document_id):
    """Handle the question-answering interface for a specific document."""

    document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    answer = None
    sources = []
    question = ""

    chat_history = ChatHistory.objects.filter( #pylint: disable=E1101
        document=document,
        user=request.user
    )

    if request.method == "POST":

        question = request.POST.get("question", "").strip()

        if question:
            result = answer_document_question(
                document,
                question
            )

            answer = result["answer"]
            sources = result["sources"]

            ChatHistory.objects.create( # pylint: disable=E1101
                document=document,
                user=request.user,
                question=question,
                answer=answer
            )
            chat_history = ChatHistory.objects.filter( # pylint: disable=E1101
                document=document,
                user=request.user
            )
    context = {
        "document": document,
        "question": question,
        "answer": answer,
        "sources": sources,
        "chat_history": chat_history
    }

    return render(
        request,
        "documents/ask_document.html",
        context
    )



@login_required
def universal_ai(request):
    """Answer questions across all PDFs belonging to the current user."""

    chat_history = UniversalChatHistory.objects.filter(
        user=request.user
    )

    if request.method == "POST":
        question = request.POST.get("question", "").strip()

        if question:
            result = answer_universal_question(request.user, question)

            answer = result.get("answer", "")
            sources = result.get("sources", [])

            # Save conversation history
            UniversalChatHistory.objects.create(
                user=request.user,
                question=question,
                answer=answer,
                sources=sources,
            )
            # Return JSON for the floating AI panel
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({
                    "answer": answer,
                    "sources": sources,
                })

            # Preserve existing full-page functionality
            request.session["latest_universal_ai"] = {
                "question": question,
                "answer": answer,
                "sources": sources,
            }

            return redirect("universal_ai")

        # Empty question
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({
                "error": "Please enter a question."
            }, status=400)

        return redirect("universal_ai")

    latest_turn = request.session.pop("latest_universal_ai", None)

    if not latest_turn:
        latest_chat = chat_history.last()

        if latest_chat:
            latest_turn = {
                "question": latest_chat.question,
                "answer": latest_chat.answer,
                "sources": latest_chat.sources,
            }

    latest_turn = latest_turn or {}

    chat_history = UniversalChatHistory.objects.filter(
        user=request.user
    )

    return render(
        request,
        "documents/universal_ai.html",
        {
            "question": latest_turn.get("question", ""),
            "answer": latest_turn.get("answer"),
            "sources": latest_turn.get("sources", []),
            "chat_history": chat_history,
        },
    )
