import logging

from django import forms
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Prefetch
from django.utils.html import format_html

from webcaf.webcaf.models import Assessment, System, UserProfile, UserSystems
from webcaf.webcaf.utils import mask_email


class UserProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=True, error_messages={"required": "Enter first name"})
    last_name = forms.CharField(max_length=150, required=True, error_messages={"required": "Enter last name"})
    email = forms.EmailField(max_length=150, required=True, error_messages={"required": "Enter an email address"})
    role = forms.ChoiceField(
        choices=UserProfile.ROLE_CHOICES, required=True, error_messages={"required": "Select a user role"}
    )
    # By default we do not pass the action field in the initial form, which makes the validation failure
    # and we capture that ant and redirect the user to the confirmation page.
    action = forms.ChoiceField(choices=[("change", "Change"), ("confirm", "Confirm")], required=True)

    logger = logging.getLogger("UserProfileForm")

    class Meta:
        model = UserProfile
        fields = ["first_name", "last_name", "email", "role"]

    def __init__(self, *args, **kwargs):
        """
        :param instance: Instance of userprofile object containing user information.
        :type instance: UserInstance

        :param initial: Initial data dictionary to be used for initialization.
        :type initial: dict
        """
        instance = kwargs.get("instance")
        if instance:
            # Set the initial values for the form fields
            initial = kwargs.setdefault("initial", {})
            initial["first_name"] = instance.user.first_name
            initial["last_name"] = instance.user.last_name
            initial["email"] = instance.user.email
        super().__init__(*args, **kwargs)

    def clean_first_name(self):
        first_name = self.cleaned_data["first_name"]
        if not first_name:
            raise ValidationError("Enter a first name")
        return first_name

    def clean_last_name(self):
        last_name = self.cleaned_data["last_name"]
        if not last_name:
            raise ValidationError("Enter a last name")
        return last_name

    def clean_role(self):
        role = self.cleaned_data["role"]
        if role == "cyber_advisor":
            raise PermissionDenied("You are not allowed to change this role")
        elif not role:
            raise ValidationError("Select a user role")
        return role

    def clean_email(self):
        email = self.cleaned_data["email"]
        if not email:
            raise ValidationError("Enter a valid email address")
        return email.lower()

    def save(self, commit=True):
        """
        Summary
        -------
        Method to save role and related user details.

        Details
        -------
        This method saves the current instance of a Role model to the UserProfile
        and updates the associated User model with new first name, last name, and email if they have changed.
        The changes are committed to the database if `commit` is True.

        :param commit: Optional boolean indicating whether to save the changes to the database. Default is True.
        :return: UserProfile object representing the saved user profile.
        """

        user_email = self.cleaned_data["email"]
        user, created = User.objects.get_or_create(
            email=user_email,
            # We pick the user with the same email and non-staff if present
            # This is needed now as staff members can also use the same email
            # for back office accounts
            is_staff=False,
            defaults={
                "username": user_email,
                "is_staff": False,
            },
        )

        # Save any updated information on the user
        user.first_name = self.cleaned_data["first_name"]
        user.last_name = self.cleaned_data["last_name"]
        user.username = user_email
        self.instance.user = user
        self.instance.user.save()

        log_message = (
            f"Created new user {user_email} {user.id} for profile {self.instance.id if self.instance.id else 'new profile'}"
            if created
            else f"User {user_email} {user.id} already exists, associating with the profile {self.instance.id if self.instance.id else 'new profile'}"
        )
        self.logger.info(mask_email(log_message))
        return super().save(commit)


class SystemMultipleChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):

        latest_assessment = obj.latest_assessments[0] if obj.latest_assessments else None

        if latest_assessment:
            assessment_info = (
                f"Last assessment: "
                f"status: {latest_assessment.get_status_display()} "
                f"period: {latest_assessment.assessment_period} "
                f"created on: ({latest_assessment.created_on:%d %b %Y})"
            )
        else:
            assessment_info = "No assessments yet"

        return format_html(
            '<span class="govuk-!-font-weight-bold">{}</span>'
            '<span class="govuk-hint govuk-!-font-size-16 '
            'govuk-!-margin-bottom-0 govuk-!-display-block">{}</span>',
            obj.name,
            assessment_info,
        )


class UserSystemsForm(forms.ModelForm):
    """
    Form for managing the systems assigned to a user profile.
    """

    systems = SystemMultipleChoiceField(
        queryset=System.objects.none(),
        required=False,
        to_field_name="uid",
        widget=forms.CheckboxSelectMultiple(
            attrs={
                "class": "govuk-checkboxes__input",
            },
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user_profile = self.instance

        # Retrieve the latest assessments for each system
        assessment_queryset = Assessment.objects.order_by("-created_on")

        # Restrict available systems to the user's organisation
        self.fields["systems"].queryset = (
            System.objects.filter(organisation=self.instance.organisation)
            .prefetch_related(
                Prefetch(
                    "assessments",
                    queryset=assessment_queryset,
                    to_attr="latest_assessments",
                )
            )
            .order_by("name")
        )

        # Preselect systems already assigned to this user
        if self.instance.pk:
            self.fields["systems"].initial = UserSystems.objects.filter(user_profile=self.instance).values_list(
                "system__uid",
                flat=True,
            )

    @transaction.atomic
    def save(self, commit=True, created_by=None):
        user_profile = super().save(commit=commit)

        if commit:
            selected_systems = self.cleaned_data["systems"]

            allowed_systems = self.fields["systems"].queryset

            # Remove systems that have been deselected
            UserSystems.objects.filter(
                user_profile=user_profile,
                system__in=allowed_systems,
            ).exclude(system__in=selected_systems).delete()

            # Create new system assignments
            for system in selected_systems:
                UserSystems.objects.get_or_create(
                    user_profile=user_profile,
                    system=system,
                    defaults={
                        "created_by": created_by,
                    },
                )

        return user_profile

    class Meta:
        model = UserProfile
        fields: list[str] = []
