from django import forms
from .models import Document

class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ('title', 'description', 'file',)

    def clean_file(self):
        file = self.cleaned_data.get('file')

        if file:
            if not file.name.lower().endswith('.pdf'):
                raise forms.ValidationError(
                    "Only PDF files are allowed."
                )

            if file.size > 5 * 1024 * 1024:
                raise forms.ValidationError(
                    "File size must be less than 5 MB."
                )

        return file
    