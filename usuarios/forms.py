from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm, SetPasswordForm

from barberos.forms import EstiloForm
from .models import Usuario

User = get_user_model()


class RedaccionCuentaMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from django.contrib.auth.password_validation import (
            get_default_password_validators,
        )
        from django.utils.html import format_html, format_html_join

        if "telefono" in self.fields:
            self.fields["telefono"].label = "Teléfono"
        campo_password = "password1" if "password1" in self.fields else "new_password1"
        campo_confirmacion = (
            "password2" if "password2" in self.fields else "new_password2"
        )
        if campo_password in self.fields:
            ayudas = []
            for validator in get_default_password_validators():
                texto = validator.get_help_text()
                for original, nuevo in (
                    ("Su contraseña", "Tu contraseña"),
                    (" su otra información personal", " tus otros datos personales"),
                    (" su ", " tu "),
                    (" sus ", " tus "),
                    ("introduzca", "introduce"),
                ):
                    texto = texto.replace(original, nuevo)
                ayudas.append((texto,))
            self.fields[campo_password].help_text = (
                format_html("<ul>{}</ul>", format_html_join("", "<li>{}</li>", ayudas))
                if ayudas
                else ""
            )
        if campo_confirmacion in self.fields:
            self.fields[campo_confirmacion].label = "Confirmar contraseña"
            self.fields[campo_confirmacion].help_text = (
                "Repite la contraseña para confirmarla."
            )


class RegistroForm(RedaccionCuentaMixin, UserCreationForm):
    email = forms.EmailField(label="Correo electrónico", required=True)

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "telefono")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Ya existe una cuenta con este correo.")
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.rol = Usuario.Rol.CLIENTE  # el registro público siempre crea Clientes
        if commit:
            user.save()
        return user


class NuevaContrasenaForm(RedaccionCuentaMixin, SetPasswordForm):
    pass


class LoginForm(AuthenticationForm):
    pass


class CorreoUnicoMixin:
    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if (
            Usuario.objects.filter(email__iexact=email)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError("Ya existe una cuenta con este correo.")
        return email


class AltaUsuarioForm(RedaccionCuentaMixin, EstiloForm, CorreoUnicoMixin, UserCreationForm):
    email = forms.EmailField(label="Correo electrónico")
    rol = forms.ChoiceField(choices=[("CLIENTE", "Cliente"), ("BARBERO", "Barbero")])

    class Meta:
        model = Usuario
        fields = ["username", "first_name", "last_name", "email", "telefono", "rol"]


class UsuarioGestionForm(EstiloForm, CorreoUnicoMixin, forms.ModelForm):
    email = forms.EmailField(label="Correo electrónico")

    class Meta:
        model = Usuario
        fields = [
            "username",
            "first_name",
            "last_name",
            "email",
            "telefono",
            "is_active",
        ]
        labels = {"is_active": "Cuenta activa", "telefono": "Teléfono"}


class FiltroUsuariosForm(EstiloForm, forms.Form):
    q = forms.CharField(
        label="Buscar nombre, usuario, correo o teléfono",
        required=False,
        max_length=100,
    )
    rol = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Todos los roles"),
            ("CLIENTE", "Cliente"),
            ("BARBERO", "Barbero"),
        ],
    )
    activo = forms.ChoiceField(
        label="Estado",
        required=False,
        choices=[("", "Todas las cuentas"), ("si", "Activas"), ("no", "Inactivas")],
    )
