
from django.contrib import messages
from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login as auth_login, get_user_model
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from .forms import RegisterForm
from .tokens import account_activation_token


def register(request):

    if request.method == 'POST':

        form = RegisterForm(request.POST)

        if form.is_valid():

            # Create user without saving immediately
            user = form.save(commit=False)

            # Keep account inactive until email verification
            user.is_active = False
            user.save()

            # Generate secure verification details
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = account_activation_token.make_token(user)

            # Build verification URL
            activation_url = request.build_absolute_uri(
                reverse(
                    'activate',
                    kwargs={
                        'uidb64': uid,
                        'token': token
                    }
                )
            )

            # Send verification email
            subject = 'Activate Your EDIS Account'

            message = (
                f'Hello {user.username},\n\n'
                f'Thank you for registering with EDIS.\n'
                f'Click the link below to activate your account:\n\n'
                f'{activation_url}\n\n'
                f'If you did not create this account, ignore this email.'
            )

            send_mail(
                subject,
                message,
                None,
                [user.email],
                fail_silently=False
            )

            return render(
                request,
                'accounts/verification_sent.html',
                {'email': user.email}
            )

    else:
        form = RegisterForm()

    return render(
        request,
        'accounts/register.html',
        {'form': form}
    )


def user_login(request):

    if request.method == 'POST':

        username = request.POST['username']
        password = request.POST['password']

        user = authenticate(
            request,
            username=username,
            password=password
        )

        if user is not None:
            auth_login(request, user)
            return redirect('home')

        else:
            return render(
                request,
                'accounts/login.html',
                {'error': 'Invalid username or password'}
            )

    return render(request, 'accounts/login.html')


def activate(request, uidb64, token):

    User = get_user_model()

    try:
        uid = urlsafe_base64_decode(uidb64).decode()
        user = User.objects.get(pk=uid)

    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if user is not None and account_activation_token.check_token(user, token):

        user.is_active = True
        user.save(update_fields=['is_active'])

        messages.success(
            request,
            'Your email has been verified. You can now log in.'
        )

        return redirect('login')

    return render(
        request,
        'accounts/activation_invalid.html'
    )

