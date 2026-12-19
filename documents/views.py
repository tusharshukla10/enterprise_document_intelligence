""" This is the views.py file for the documents app.
It contains the view functions that handle requests and return responses for the documents app."""

import re
import json
from django.http import FileResponse, JsonResponse
from django.contrib import messages
from django.shortcuts import get_object_or_404, render, redirect
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.core.paginator import Paginator
from django.db.models.functions import Lower
from django.contrib.postgres.search import SearchVector, SearchQuery, SearchRank
from django.db import transaction
from django.db.models import Case, When, Value, IntegerField, Q, Count
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from .services import ( extract_and_save_pages,
                        create_document_chunks,
                        answer_document_question,
                        answer_universal_question)
from .models import (Document,
                    DocumentPage,
                    ChatHistory,
                    UniversalChatHistory,
                    UniversalChatSession)
from .forms import DocumentForm
from .tasks import process_document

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

    """Handle document uploads and schedule background processing."""

    if request.method == 'POST':
        form = DocumentForm(request.POST, request.FILES)

        if form.is_valid():
            document = form.save(commit=False)
            document.uploaded_by = request.user
            document.save()

            transaction.on_commit(
                lambda: process_document.delay(document.id)
            )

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

    documents_qs = Document.objects.filter(
        uploaded_by=request.user,
        is_current=True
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
    """Handle separate Universal AI conversations for each user."""

    chat_history = UniversalChatHistory.objects.filter(
        user=request.user
    ).order_by("-created_at", "-id")

    # -----------------------------------------------
    # 1. Load history for the floating AI panel
    # -----------------------------------------------

    if (
        request.method == "GET"
        and request.headers.get("X-Requested-With") == "XMLHttpRequest"
        and request.GET.get("history") == "1"
    ):
        session_id = request.session.get(
            "active_universal_chat_session_id"
        )

        chat_session = (
            UniversalChatSession.objects.filter(
                id=session_id,
                user=request.user
            ).first()
            if session_id
            else None
        )

        messages = (
            chat_session.messages.order_by("created_at", "id")
            if chat_session
            else UniversalChatHistory.objects.none()
        )

        return JsonResponse({
            "session_id": chat_session.id if chat_session else None,
            "history": [
                {
                    "chat_id": chat.id,
                    "question": chat.question,
                    "answer": chat.answer,
                    "sources": chat.sources,
                }
                for chat in messages
            ],
        })

    # -----------------------------------------------
    # 2. Start a new conversation
    # -----------------------------------------------

    if request.method == "GET" and request.GET.get("new_chat") == "1":

        request.session.pop(
            "active_universal_chat_session_id",
            None
        )

        return redirect("universal_ai")

    # -----------------------------------------------
    # 3. Handle a new question
    # -----------------------------------------------

    if request.method == "POST":

        question = request.POST.get("question", "").strip()

        if not question:

            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse(
                    {"error": "Please enter a question."},
                    status=400
                )

            return redirect("universal_ai")

        session_id = request.session.get(
            "active_universal_chat_session_id"
        )

        chat_session = (
            UniversalChatSession.objects.filter(
                id=session_id,
                user=request.user
            ).first()
            if session_id
            else None
        )

        # Create a new session if no active session exists
        if not chat_session:

            chat_session = UniversalChatSession.objects.create(
                user=request.user,
                title=question[:200],
            )

            request.session["active_universal_chat_session_id"] = (
                chat_session.id
            )

        # Generate the AI answer using existing RAG function
        result = answer_universal_question(
            request.user,
            question
        )

        answer = result.get("answer", "")
        sources = result.get("sources", [])

        # Save question and answer in the selected session
        chat = UniversalChatHistory.objects.create(
            user=request.user,
            session=chat_session,
            question=question,
            answer=answer,
            sources=sources,
        )

        # Update the session's last activity time
        chat_session.save()

        # Return response to floating panel
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":

            return JsonResponse({
                "chat_id": chat.id,
                "session_id": chat_session.id,
                "question": question,
                "answer": answer,
                "sources": sources,
            })

        return redirect("universal_ai")

    # -----------------------------------------------
    # 4. Select a conversation from chat history
    # -----------------------------------------------

    requested_session_id = request.GET.get("session_id")

    if requested_session_id:

        if requested_session_id.isdigit():

            selected_session = UniversalChatSession.objects.filter(
                id=int(requested_session_id),
                user=request.user
            ).first()

            if selected_session:

                request.session["active_universal_chat_session_id"] = (
                    selected_session.id
                )

            else:

                request.session.pop(
                    "active_universal_chat_session_id",
                    None
                )

        else:

            request.session.pop(
                "active_universal_chat_session_id",
                None
            )

    # -----------------------------------------------
    # 5. Select a conversation from a source link
    # -----------------------------------------------

    requested_chat_id = request.GET.get("chat_id")
    selected_chat = None

    if requested_chat_id:

        if requested_chat_id.isdigit():

            selected_chat = (
                chat_history.filter(
                    id=int(requested_chat_id)
                )
                .select_related("session")
                .first()
            )

        if selected_chat and selected_chat.session_id:

            request.session["active_universal_chat_session_id"] = (
                selected_chat.session_id
            )

        else:

            request.session.pop(
                "active_universal_chat_session_id",
                None
            )

    # -----------------------------------------------
    # 6. Get the currently active conversation
    # -----------------------------------------------

    session_id = request.session.get(
        "active_universal_chat_session_id"
    )

    chat_session = (
        UniversalChatSession.objects.filter(
            id=session_id,
            user=request.user
        ).first()
        if session_id
        else None
    )

    session_messages = (
        chat_session.messages.order_by("created_at", "id")
        if chat_session
        else UniversalChatHistory.objects.none()
    )

    # -----------------------------------------------
    # 7. Get the latest turn
    # -----------------------------------------------

    latest_turn = None

    if selected_chat:

        latest_turn = {
            "chat_id": selected_chat.id,
            "question": selected_chat.question,
            "answer": selected_chat.answer,
            "sources": selected_chat.sources,
        }

    elif session_messages.exists():

        latest_chat = session_messages.last()

        latest_turn = {
            "chat_id": latest_chat.id,
            "question": latest_chat.question,
            "answer": latest_chat.answer,
            "sources": latest_chat.sources,
        }

    latest_turn = latest_turn or {}

    # -----------------------------------------------
    # 8. Get all conversations belonging to the user
    # -----------------------------------------------

    chat_sessions = UniversalChatSession.objects.filter(
        user=request.user
    ).prefetch_related("messages")

    # Older messages created before session support
    legacy_chat_history = chat_history.filter(
        session__isnull=True
    )

    # -----------------------------------------------
    # 9. Render the Universal AI page
    # -----------------------------------------------

    return render(
        request,
        "documents/universal_ai.html",
        {
            "chat_id": latest_turn.get("chat_id"),
            "question": latest_turn.get("question", ""),
            "answer": latest_turn.get("answer"),
            "sources": latest_turn.get("sources", []),

            "chat_history": chat_history,
            "chat_sessions": chat_sessions,
            "chat_session": chat_session,
            "session_messages": session_messages,
            "legacy_chat_history": legacy_chat_history,
        },
    )


@login_required
@require_POST
def delete_universal_chat(request, session_id):


    chat_session = get_object_or_404(
        UniversalChatSession,
        id=session_id,
        user=request.user
    )

    chat_session.delete()

    if request.session.get("active_universal_chat_session_id") == session_id:
        request.session.pop(
            "active_universal_chat_session_id",
            None
        )

    messages.success(request, "Conversation deleted successfully.")

    return redirect("universal_ai")


@login_required
@require_POST
def edit_universal_chat(request, session_id):
    chat_session = get_object_or_404(
        UniversalChatSession,
        id=session_id,
        user=request.user
    )

    try:
        data = json.loads(request.body)
        new_title = data.get("title", "").strip()

    except json.JSONDecodeError:
        return JsonResponse(
            {"error": "Invalid JSON"},
            status=400
        )

    if not new_title:
        return JsonResponse(
            {"error": "Title cannot be empty"},
            status=400
        )

    chat_session.title = new_title[:200]
    chat_session.save(update_fields=["title"])

    return JsonResponse({
        "id": chat_session.id,
        "title": chat_session.title
    })


@login_required
def search_universal_ai_chat(request):

    search_query = request.GET.get("q", "").strip()

    sessions = (
        UniversalChatSession.objects
        .filter(user=request.user)
        .annotate(message_count=Count("messages"))
    )

    if search_query:
        sessions = sessions.filter(
            Q(title__icontains=search_query)
            | Q(messages__question__icontains=search_query)
            | Q(messages__answer__icontains=search_query)
        ).distinct()

    sessions = sessions.order_by("-updated_at")

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        results = [
            {
                "id": session.id,
                "title": session.title,
                "message_count": session.message_count,
                "updated_at": session.updated_at.strftime("%d %b %Y, %I:%M %p"),
            }
            for session in sessions[:30]
        ]

        return JsonResponse({
            "results": results,
            "query": search_query
        })

    return render(
        request,
        "documents/universal_ai.html",
        {
            "chat_sessions": sessions,
            "search_query": search_query,
        },
    )

@login_required
def document_version_history(request, document_id):
    """Display all versions belonging to a document."""

    selected_document = get_object_or_404(
        Document,
        id=document_id,
        uploaded_by=request.user
    )

    versions = Document.objects.filter(
        document_group=selected_document.document_group,
        uploaded_by=request.user
    ).order_by('-version_number')

    context = {
        'document': selected_document,
        'versions': versions,
        'total_versions': versions.count(),
    }

    return render(
        request,
        'documents/document_versions.html',
        context
    )