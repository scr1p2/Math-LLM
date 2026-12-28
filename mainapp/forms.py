"""Forms used by the main application."""

import re

from django import forms
from django.conf import settings

from utility_scripts.curriculum import (
    ALL_CONCEPTS,
    ALL_TECHNIQUES,
    CONCEPT_ORDER,
    DIFFICULTIES,
    MATH_BRANCHES,
    PROBLEM_STYLES,
    TECHNIQUE_ORDER,
)
from utility_scripts.problem_text import strip_code_fences

MAX_UPLOAD_BYTES = 15_000_000
MIN_PROBLEM_CHARS = 10


class GeneratorForm(forms.Form):
    """Validate the problem-generator selections.

    The template renders the concept checklist manually so it can group the
    taxonomy by domain. This form is the single source of truth for validation.
    """

    concepts = forms.MultipleChoiceField(
        choices=(),
        error_messages={
            "required": "Select at least one mathematics concept.",
            "invalid_choice": "Unknown mathematics concept: %(value)s.",
        },
    )
    style = forms.ChoiceField(
        choices=[(value, value) for value in PROBLEM_STYLES],
        required=False,
        initial="mixed",
        error_messages={"invalid_choice": "Choose a valid problem style."},
    )
    difficulty = forms.ChoiceField(
        choices=[(value, value) for value in DIFFICULTIES],
        required=False,
        initial="medium",
        error_messages={"invalid_choice": "Choose a valid difficulty."},
    )
    count = forms.IntegerField(
        required=False,
        initial=3,
        min_value=1,
        max_value=settings.GENERATOR_MAX_PROBLEMS,
        error_messages={
            "invalid": "The number of problems must be a whole number.",
            "min_value": "Choose between 1 and %(limit_value)d problems.",
            "max_value": "Choose between 1 and %(limit_value)d problems.",
        },
    )
    include_solutions = forms.BooleanField(required=False)
    deep_reasoning = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["concepts"].choices = [
            (concept, concept)
            for concept in sorted(ALL_CONCEPTS, key=CONCEPT_ORDER.get)
        ]
        # Read the configured limits at request time so test overrides and
        # environment changes take effect without re-importing the module.
        self.fields["count"].max_value = settings.GENERATOR_MAX_PROBLEMS
        self.fields["count"].widget.attrs["max"] = (
            settings.GENERATOR_MAX_PROBLEMS
        )

    def clean_concepts(self):
        concepts = self.cleaned_data["concepts"]
        unique = sorted(
            set(concepts),
            key=lambda concept: CONCEPT_ORDER.get(concept, 10**6),
        )
        if len(unique) > settings.GENERATOR_MAX_CONCEPTS:
            raise forms.ValidationError(
                "Select at most %(max)s concepts at a time.",
                params={"max": settings.GENERATOR_MAX_CONCEPTS},
                code="too_many_concepts",
            )
        return unique

    def clean_style(self):
        return self.cleaned_data.get("style") or "mixed"

    def clean_difficulty(self):
        return self.cleaned_data.get("difficulty") or "medium"

    def clean_count(self):
        return self.cleaned_data.get("count") or 3


def first_form_error(form: GeneratorForm) -> str:
    """Return the first user-facing error from a bound generator form."""
    for errors in form.errors.values():
        if errors:
            return errors[0]
    return "Invalid generator options."


class SolverImageForm(forms.Form):
    """Validate an uploaded problem image before it reaches the vision model."""

    fileInput = forms.FileField(
        error_messages={"required": "Please upload an image before submitting."},
    )

    def clean_fileInput(self):
        uploaded_file = self.cleaned_data["fileInput"]
        content_type = getattr(uploaded_file, "content_type", "") or ""
        if content_type and not content_type.startswith("image/"):
            raise forms.ValidationError(
                "Please upload an image file (PNG, JPEG, or another image format)."
            )
        if uploaded_file.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError(
                "The image is too large. Please upload a file smaller than 15 MB."
            )
        return uploaded_file


class SolverRequestForm(forms.Form):
    """Validate a solver request before the model is asked to solve it.

    The form is the single server-side source of truth for branch, technique,
    and typed-problem constraints. It does not decide whether the text is a
    math problem; that check is performed by the validator model.
    """

    problem = forms.CharField(required=False, strip=True)
    branch = forms.ChoiceField(
        choices=(),
        error_messages={
            "required": "Choose the branch of mathematics.",
            "invalid_choice": "Choose a valid branch of mathematics.",
        },
    )
    techniques = forms.MultipleChoiceField(
        choices=(),
        required=False,
        error_messages={
            "invalid_choice": "Unknown solving technique: %(value)s.",
        },
    )
    additional_technique = forms.CharField(required=False, max_length=200)
    started_at = forms.CharField(required=False)
    source = forms.ChoiceField(
        choices=(("text", "Text"), ("image", "Image")),
        required=False,
        initial="text",
    )
    deep_reasoning = forms.BooleanField(required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["problem"].max_length = settings.MAX_SOLVER_PROBLEM_CHARS
        self.fields["branch"].choices = [
            (branch, branch) for branch in MATH_BRANCHES
        ]
        self.fields["techniques"].choices = [
            (technique, technique)
            for technique in sorted(ALL_TECHNIQUES, key=TECHNIQUE_ORDER.get)
        ]

    def clean_problem(self):
        problem = strip_code_fences(self.cleaned_data.get("problem") or "")
        if not problem:
            raise forms.ValidationError("Enter a math problem.")
        if len(problem) < MIN_PROBLEM_CHARS:
            raise forms.ValidationError(
                "Enter a complete math problem of at least "
                f"{MIN_PROBLEM_CHARS} characters."
            )
        if re.search(r"https?://|www\.", problem, flags=re.IGNORECASE):
            raise forms.ValidationError("Remove links from the problem text.")
        if re.search(r"<[^>]+>", problem):
            raise forms.ValidationError("Remove HTML from the problem text.")
        return problem

    def clean_techniques(self):
        techniques = self.cleaned_data.get("techniques") or []
        ordered = sorted(set(techniques), key=TECHNIQUE_ORDER.get)
        if len(ordered) > settings.MAX_SOLVER_TECHNIQUES:
            raise forms.ValidationError(
                "Select at most %(max)s techniques at a time.",
                params={"max": settings.MAX_SOLVER_TECHNIQUES},
                code="too_many_techniques",
            )
        return ordered

    def clean(self):
        cleaned_data = super().clean()
        branch = cleaned_data.get("branch")
        techniques = cleaned_data.get("techniques")
        if branch and techniques:
            allowed = set(MATH_BRANCHES.get(branch, ()))
            mismatched = [technique for technique in techniques if technique not in allowed]
            if mismatched:
                self.add_error(
                    "techniques",
                    "These techniques do not belong to "
                    f"{branch}: {', '.join(mismatched)}.",
                )
        return cleaned_data


def first_solver_error(form: SolverRequestForm | SolverImageForm) -> str:
    """Return the first user-facing error from a bound solver form."""
    for errors in form.errors.values():
        if errors:
            return errors[0]
    return "Invalid solver request."
