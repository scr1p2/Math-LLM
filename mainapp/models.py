"""Database models for the main application."""

from django.conf import settings
from django.db import models


class HistoryEntry(models.Model):
    """A user-owned solver, generator, or graph snapshot."""

    class Kind(models.TextChoices):
        SOLVER = "solver", "Solver"
        GENERATOR = "generator", "Generator"
        GRAPH = "graph", "Graph"

    class Status(models.TextChoices):
        IN_PROGRESS = "in_progress", "In progress"
        COMPLETE = "complete", "Complete"
        FAILED = "failed", "Failed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="history_entries",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.IN_PROGRESS,
    )
    title = models.CharField(max_length=200)
    payload = models.JSONField(default=dict)
    checkpoint = models.JSONField(null=True, blank=True)
    pdf = models.FileField(upload_to="history/%Y/%m/", blank=True, null=True)
    pdf_filename = models.CharField(max_length=255, blank=True)
    pdf_content_type = models.CharField(max_length=100, blank=True)
    pdf_size_bytes = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_saved_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["user", "status", "-created_at"]),
            models.Index(fields=["user", "kind", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} history entry #{self.pk}"
