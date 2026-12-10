from django import forms


class ShrinkSettingsForm(forms.Form):
    """The Settings page's "Shrink new images". `shrink_posted` tells an unticked box from a post
    that doesn't carry the setting."""

    shrink_new_images = forms.BooleanField(label='Shrink new images', required=False)
    shrink_posted = forms.CharField(label='Images', required=True)
