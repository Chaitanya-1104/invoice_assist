from datetime import date, datetime
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Invoice, PaymentSchedule

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


def _authorize(invoice, actor):
    if not getattr(actor, "is_authenticated", False):
        raise ValidationError("An authenticated user is required.")
    if not (actor.is_staff or invoice.vendor.owner_id == actor.pk):
        raise ValidationError("Only the invoice owner or a staff user can manage its payment.")


@transaction.atomic
def schedule_payment(invoice_id, scheduled_for, actor):
    invoice = Invoice.objects.select_for_update().select_related("vendor").get(pk=invoice_id)
    _authorize(invoice, actor)
    if invoice.status != Invoice.Status.APPROVED:
        raise ValidationError("Only approved invoices can be scheduled for payment.")
    if invoice.anomaly_alerts.filter(is_resolved=False).exists():
        raise ValidationError("Resolve all anomaly alerts before scheduling payment.")
    if invoice.total_amount is None or invoice.total_amount <= 0:
        raise ValidationError("The invoice must have a positive total before scheduling payment.")
    if (
        not isinstance(scheduled_for, date)
        or isinstance(scheduled_for, datetime)
        or scheduled_for < timezone.localdate()
    ):
        raise ValidationError("The payment date must be today or a future date.")
    if not _CURRENCY_RE.fullmatch(invoice.currency):
        raise ValidationError("A valid invoice currency is required to schedule payment.")
    if not invoice.line_items.exists():
        raise ValidationError("The invoice must have extracted line items before scheduling payment.")

    schedule = (
        PaymentSchedule.objects.select_for_update()
        .filter(invoice=invoice)
        .first()
    )
    if schedule is None:
        return PaymentSchedule.objects.create(
            invoice=invoice,
            scheduled_for=scheduled_for,
            amount=invoice.total_amount,
            currency=invoice.currency,
            created_by=actor,
            updated_by=actor,
        )
    if schedule.status in {PaymentSchedule.Status.PAID, PaymentSchedule.Status.FAILED}:
        raise ValidationError("A paid or failed payment schedule cannot be changed.")

    schedule.scheduled_for = scheduled_for
    schedule.amount = invoice.total_amount
    schedule.currency = invoice.currency
    schedule.status = PaymentSchedule.Status.SCHEDULED
    schedule.cancelled_at = None
    schedule.updated_by = actor
    schedule.save(
        update_fields=[
            "scheduled_for",
            "amount",
            "currency",
            "status",
            "cancelled_at",
            "updated_by",
            "updated_at",
        ]
    )
    return schedule


@transaction.atomic
def cancel_payment_schedule(schedule_id, actor):
    schedule = PaymentSchedule.objects.select_for_update().select_related("invoice__vendor").get(
        pk=schedule_id
    )
    _authorize(schedule.invoice, actor)
    if schedule.status == PaymentSchedule.Status.CANCELLED:
        return schedule
    if schedule.status != PaymentSchedule.Status.SCHEDULED:
        raise ValidationError("Only scheduled payments can be cancelled.")

    schedule.status = PaymentSchedule.Status.CANCELLED
    schedule.cancelled_at = timezone.now()
    schedule.updated_by = actor
    schedule.save(update_fields=["status", "cancelled_at", "updated_by", "updated_at"])
    return schedule
