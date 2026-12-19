from django import forms
from .models import FeedItem


class DateTimePicker(forms.DateTimeInput):
    """Browser date-and-time picker, to the minute.

    Never include seconds in the value: browsers count valid times in one-minute
    steps from it, so 14:51:06 makes them reject every time not ending in :06.
    """
    input_type = 'datetime-local'

    def __init__(self, attrs=None):
        super().__init__(attrs, format='%Y-%m-%dT%H:%M')


class FeedItemForm(forms.ModelForm):
    class Meta:
        model = FeedItem
        exclude = ('scope', 'slug', 'is_pinned', 'created_by', 'created_at', 'updated_at')
        widgets = {
            'summary': forms.TextInput(attrs={'maxlength': 300, 'placeholder': 'Short teaser shown on the feed card'}),
            'body': forms.Textarea(attrs={'rows': 6}),
            'event_date': DateTimePicker(),
            'published_at': DateTimePicker(),
            'expires_at': DateTimePicker(),
        }

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get('is_featured') and not cleaned_data.get('expires_at'):
            self.add_error('expires_at', "Required unless this item is marked as Featured (kept indefinitely).")
        return cleaned_data