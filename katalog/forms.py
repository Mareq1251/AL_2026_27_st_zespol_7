from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.db import transaction
from django.utils import timezone

from .historia import zarejestruj_zdarzenie
from .models import Rezerwacja, Zasob, ZdarzenieHistorii
from .roles import przypisz_domyslna_role
from .services import znajdz_kolidujace_rezerwacje

User = get_user_model()


class RejestracjaForm(UserCreationForm):
    """
    Formularz publicznej rejestracji konta (PAU-04, F01).
    Notatka na obronę: celowo nie wystawiamy tu żadnego pola 'rola', 'groups' ani 'is_staff'.
    Nawet jakby ktoś dopisał takie pola w żądaniu POST (np. przez DevTools/curl),
    ModelForm przyjmuje wyłącznie pola z listy Meta.fields i nadaje rolę Student.
    """

    first_name = forms.CharField(
        label="Imię",
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"autocomplete": "given-name"}),
    )
    last_name = forms.CharField(
        label="Nazwisko",
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={"autocomplete": "family-name"}),
    )
    email = forms.EmailField(
        label="Adres e-mail",
        required=True,
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = [
            "username",
            "first_name",
            "last_name",
            "email",
            "password1",
            "password2",
        ]

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if not email:
            raise forms.ValidationError("Podaj adres e-mail.")
        # W domyślnym modelu User Django pole email nie ma unique=True w bazie,
        # więc pilnujemy unikalności bez uwzględniania wielkości liter (zgodnie z diagramem: U * email).
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Konto powiązane z tym adresem e-mail już istnieje."
            )
        return email

    def clean_first_name(self):
        imie = (self.cleaned_data.get("first_name") or "").strip()
        if not imie:
            raise forms.ValidationError("Podaj imię.")
        return imie

    def clean_last_name(self):
        nazwisko = (self.cleaned_data.get("last_name") or "").strip()
        if not nazwisko:
            raise forms.ValidationError("Podaj nazwisko.")
        return nazwisko

    def save(self, commit=True):
        uzytkownik = super().save(commit=False)
        uzytkownik.email = self.cleaned_data["email"]
        uzytkownik.first_name = self.cleaned_data["first_name"]
        uzytkownik.last_name = self.cleaned_data["last_name"]
        uzytkownik.is_staff = False
        uzytkownik.is_superuser = False
        uzytkownik.is_active = True

        if commit:
            with transaction.atomic():
                uzytkownik.save()
                przypisz_domyslna_role(uzytkownik)
                zarejestruj_zdarzenie(
                    rodzaj_operacji=ZdarzenieHistorii.RodzajOperacji.ZMIANA_KONTA,
                    wykonawca=uzytkownik,
                    dotyczy_uzytkownika=uzytkownik,
                    opis="Utworzono konto przez publiczną rejestrację (rola domyślna: Student).",
                )
        return uzytkownik


class FiltrZasobowForm(forms.Form):
    """
    Formularz filtrowania katalogu i sprawdzania dostępności zasobów (PAU-03, F04, F05).
    Przesyłany metodą GET, więc można udostępnić link z filtrami i nic nie modyfikuje w bazie.
    """

    typ = forms.ChoiceField(
        label="Typ zasobu",
        required=False,
        choices=[("", "Wszystkie typy")] + list(Zasob.Typ.choices),
    )
    lokalizacja = forms.CharField(
        label="Lokalizacja",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "placeholder": "np. Budynek A, Magazyn...",
                "list": "lokalizacje-podpowiedzi",
            }
        ),
    )
    fraza = forms.CharField(
        label="Nazwa lub parametry",
        required=False,
        max_length=150,
        widget=forms.TextInput(
            attrs={"placeholder": "np. projektor, HDMI, tablica..."}
        ),
    )
    dostepny_od = forms.DateTimeField(
        label="Wolny od",
        required=False,
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M",
            attrs={"type": "datetime-local"},
        ),
    )
    dostepny_do = forms.DateTimeField(
        label="Wolny do",
        required=False,
        widget=forms.DateTimeInput(
            format="%Y-%m-%dT%H:%M",
            attrs={"type": "datetime-local"},
        ),
    )
    tylko_wolne = forms.BooleanField(
        label="Pokaż tylko wolne w podanym terminie",
        required=False,
    )
    stan_aktywnosci = forms.ChoiceField(
        label="Widoczność zasobów",
        required=False,
        choices=[
            ("aktywne", "Tylko aktywne"),
            ("wszystkie", "Aktywne i nieaktywne"),
            ("nieaktywne", "Tylko nieaktywne"),
        ],
        initial="aktywne",
    )

    def __init__(self, *args, czy_admin=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.czy_admin = czy_admin
        if not czy_admin:
            self.fields.pop("stan_aktywnosci", None)

    def clean(self):
        cleaned = super().clean()
        od = cleaned.get("dostepny_od")
        do = cleaned.get("dostepny_do")

        if bool(od) != bool(do):
            brakujace = "dostepny_do" if od else "dostepny_od"
            self.add_error(
                brakujace,
                "Aby sprawdzić dostępność, uzupełnij obie daty (początek i koniec przedziału).",
            )
        elif od and do and od >= do:
            self.add_error(
                "dostepny_do",
                "Koniec sprawdzanego przedziału musi być późniejszy od początku.",
            )

        if not self.czy_admin:
            cleaned["stan_aktywnosci"] = "aktywne"
        elif not cleaned.get("stan_aktywnosci"):
            cleaned["stan_aktywnosci"] = "aktywne"

        return cleaned


class RezerwacjaForm(forms.ModelForm):
    """
    Formularz nowej rezerwacji dla wybranego zasobu (F06, F07).
    Sprawdza wstępnie kolizje dla lepszego UX, ale rozstrzygający zapis i tak idzie
    przez serwis w transakcji chronionej przez PostgreSQL ExclusionConstraint.
    """

    class Meta:
        model = Rezerwacja
        fields = ["poczatek", "koniec", "cel"]
        widgets = {
            "poczatek": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M",
                attrs={"type": "datetime-local"},
            ),
            "koniec": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M",
                attrs={"type": "datetime-local"},
            ),
            "cel": forms.Textarea(
                attrs={
                    "rows": 3,
                    "placeholder": "Opisz krótko cel rezerwacji (np. zajęcia projektowe, obrona, koło naukowe)...",
                }
            ),
        }

    def clean_cel(self):
        cel = (self.cleaned_data.get("cel") or "").strip()
        if not cel:
            raise forms.ValidationError("Podaj cel wykorzystania zasobu.")
        return cel

    def clean(self):
        cleaned = super().clean()
        poczatek = cleaned.get("poczatek")
        koniec = cleaned.get("koniec")

        if poczatek and poczatek < timezone.now():
            self.add_error(
                "poczatek",
                "Rezerwacja nie może rozpoczynać się w przeszłości.",
            )

        if poczatek and koniec and poczatek >= koniec:
            self.add_error(
                "koniec",
                "Koniec musi być późniejszy od początku.",
            )

        if (
            poczatek
            and koniec
            and poczatek < koniec
            and self.instance.zasob_id
        ):
            kolizja = znajdz_kolidujace_rezerwacje(
                zasob=self.instance.zasob,
                poczatek=poczatek,
                koniec=koniec,
                pomin_rezerwacje_id=self.instance.pk,
            )
            if kolizja.exists():
                raise forms.ValidationError(
                    "Ten zasób jest już zarezerwowany "
                    "w wybranym terminie. Wybierz inne godziny."
                )

        return cleaned


class EdycjaRezerwacjiForm(forms.ModelForm):
    """
    Formularz edycji własnej przyszłej rezerwacji (PAU-06, F08).
    Pozwala zmienić również zasób (spośród aktywnych), termin oraz cel.
    """

    class Meta:
        model = Rezerwacja
        fields = ["zasob", "poczatek", "koniec", "cel"]
        widgets = {
            "poczatek": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M",
                attrs={"type": "datetime-local"},
            ),
            "koniec": forms.DateTimeInput(
                format="%Y-%m-%dT%H:%M",
                attrs={"type": "datetime-local"},
            ),
            "cel": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["zasob"].queryset = Zasob.objects.filter(
            aktywny=True
        ).order_by("nazwa")
        self.fields["zasob"].label = "Zasób"

    def clean_cel(self):
        cel = (self.cleaned_data.get("cel") or "").strip()
        if not cel:
            raise forms.ValidationError("Podaj cel wykorzystania zasobu.")
        return cel

    def clean(self):
        cleaned = super().clean()
        zasob = cleaned.get("zasob")
        poczatek = cleaned.get("poczatek")
        koniec = cleaned.get("koniec")

        if zasob and not zasob.aktywny:
            self.add_error("zasob", "Wybrany zasób jest nieaktywny.")

        # W modelu Rezerwacja.clean() warunek przeszłości sprawdza tylko self._state.adding,
        # więc przy edycji istniejącej rezerwacji pilnujemy tutaj, żeby nie cofnąć terminu w przeszłość.
        if poczatek and poczatek < timezone.now():
            self.add_error(
                "poczatek",
                "Nowy termin rozpoczęcia nie może być w przeszłości.",
            )

        if poczatek and koniec and poczatek >= koniec:
            self.add_error(
                "koniec",
                "Koniec musi być późniejszy od początku.",
            )

        if zasob and poczatek and koniec and poczatek < koniec:
            kolizja = znajdz_kolidujace_rezerwacje(
                zasob=zasob,
                poczatek=poczatek,
                koniec=koniec,
                pomin_rezerwacje_id=self.instance.pk,
            )
            if kolizja.exists():
                raise forms.ValidationError(
                    "Wybrany zasób jest już zajęty w tym terminie. "
                    "Dotychczasowa rezerwacja nie została zmieniona."
                )

        return cleaned


class OdrzucenieRezerwacjiForm(forms.Form):
    """Formularz decyzji odrzucającej zgłoszenie — wymusza niepuste uzasadnienie (F10)."""

    uzasadnienie = forms.CharField(
        label="Uzasadnienie odrzucenia",
        required=True,
        max_length=1000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "Podaj przyczynę odrzucenia rezerwacji (wymagane, widoczne dla autora zgłoszenia)...",
            }
        ),
    )

    def clean_uzasadnienie(self):
        tekst = (self.cleaned_data.get("uzasadnienie") or "").strip()
        if not tekst:
            raise forms.ValidationError(
                "Odrzucenie rezerwacji wymaga podania uzasadnienia."
            )
        return tekst