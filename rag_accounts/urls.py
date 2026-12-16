from django.contrib.auth import views as auth
from django.urls import path
from .views import RecoveryRequest

urlpatterns = [
    path("login/", auth.LoginView.as_view(template_name="rag_accounts/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("password_change/", auth.PasswordChangeView.as_view(), name="password_change"),
    path("password_change/done/", auth.PasswordChangeDoneView.as_view(), name="password_change_done"),
    path("password_reset/", RecoveryRequest.as_view(), name="password_reset"),
    path("password_reset/done/", auth.PasswordResetDoneView.as_view(template_name="rag_accounts/sent.html"), name="password_reset_done"),
    path("reset/<uidb64>/<token>/", auth.PasswordResetConfirmView.as_view(template_name="rag_accounts/confirm.html"), name="password_reset_confirm"),
    path("reset/done/", auth.PasswordResetCompleteView.as_view(template_name="rag_accounts/complete.html"), name="password_reset_complete"),
]
