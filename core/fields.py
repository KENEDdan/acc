from django import forms
from django.db import models

from core.images import ACCEPT_ATTRIBUTE, normalize_image


class WebImageFormField(forms.ImageField):
    """Accepts any common image format and hands back one browsers can display."""
    default_validators = []  # Django's goes by file name; normalize_image checks the contents

    def to_python(self, data):
        upload = super(forms.ImageField, self).to_python(data)
        return None if upload is None else normalize_image(upload)

    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        if 'accept' in attrs:
            attrs['accept'] = ACCEPT_ATTRIBUTE
        return attrs


class WebImageField(models.ImageField):
    """Use for every uploaded picture, so all forms and the admin share one set of rules."""

    def formfield(self, **kwargs):
        return super().formfield(**{'form_class': WebImageFormField, **kwargs})
