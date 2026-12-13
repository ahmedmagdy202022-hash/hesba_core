"""«المساهمين» (HG-146): the owner's and the accountant's screen for shareholders, their withdrawals and each one's printable statement."""

from datetime import date
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from cashboxes.models import Cashbox
from entities import scope as entity_scope
from printing.company import company_details
from reports.navigation import display_name

from .models import Shareholder, ShareholderWithdrawal
from .services import add_shareholder, can_manage, cancel_withdrawal, record_withdrawal, statement, total, withdrawals

WORDS = {
    "ar": {
        "title": "المساهمين", "intro": "سحب المساهم بيخرج من الخزنة وبيقلل رصيدها، ومش بيأثر على ربح الشركة ولا ربح أي مشروع (بيتسجل في جاري الشركاء). صاحب الحساب والمحاسب بس هما اللي يشوفوا الشاشة دي.",
        "name": "الاسم", "phone": "التليفون", "notes": "ملاحظات", "add": "إضافة مساهم", "added": "اتضاف المساهم.",
        "withdraw": "سحب جديد", "shareholder": "المساهم", "cashbox": "الخزنة", "amount": "المبلغ", "date": "التاريخ", "note": "البيان",
        "save": "سجّل السحب", "saved": "اتسجل السحب {number} واتخصم من الخزنة.", "total": "إجمالي المسحوب", "statement": "كشف حساب",
        "empty": "مفيش مساهمين لسه.", "no_rows": "مفيش مسحوبات في الفترة دي.", "number": "الرقم", "status": "الحالة", "cancelled": "ملغي", "reversal": "رجع للخزنة",
        "posted": "مسجّل", "cancel": "إلغاء", "reason": "سبب الإلغاء", "cancelled_ok": "اتلغى السحب ورجع المبلغ للخزنة.",
        "need_reason": "اكتب سبب الإلغاء.", "bad_amount": "اكتب مبلغ صحيح.", "bad_date": "اكتب تاريخ صحيح.", "back": "رجوع",
        "print": "اطبع", "from": "من", "to": "إلى", "show": "عرض", "brought_forward": "مسحوب قبل الفترة", "period_total": "مسحوب في الفترة",
        "closing": "إجمالي المسحوب حتى آخر الفترة", "running": "الإجمالي", "period": "الفترة", "all_time": "من البداية", "printed": "طُبع بواسطة",
        "no_cashbox": "مفيش خزنة شغالة.",
    },
    "en": {
        "title": "Shareholders", "intro": "A shareholder's withdrawal leaves the cashbox and lowers its balance. It does not touch the company's or any project's profit (it is booked to the partners' current account). Only the account owner and the accountant see this screen.",
        "name": "Name", "phone": "Phone", "notes": "Notes", "add": "Add shareholder", "added": "Shareholder added.",
        "withdraw": "New withdrawal", "shareholder": "Shareholder", "cashbox": "Cashbox", "amount": "Amount", "date": "Date", "note": "Description",
        "save": "Record withdrawal", "saved": "Withdrawal {number} recorded and paid out of the cashbox.", "total": "Total withdrawn", "statement": "Statement",
        "empty": "No shareholders yet.", "no_rows": "No withdrawals in this period.", "number": "No.", "status": "Status", "cancelled": "Cancelled", "reversal": "Returned to the cashbox",
        "posted": "Recorded", "cancel": "Cancel", "reason": "Reason", "cancelled_ok": "Withdrawal cancelled; the money is back in the cashbox.",
        "need_reason": "Write the reason for cancelling.", "bad_amount": "Enter a valid amount.", "bad_date": "Enter a valid date.", "back": "Back",
        "print": "Print", "from": "From", "to": "To", "show": "Show", "brought_forward": "Withdrawn before the period", "period_total": "Withdrawn in the period",
        "closing": "Total withdrawn to the period's end", "running": "Total", "period": "Period", "all_time": "From the start", "printed": "Printed by",
        "no_cashbox": "No active cashbox.",
    },
}


def _lang(request):
    return "en" if (request.GET.get("lang") or request.POST.get("lang")) == "en" else "ar"


def owner_only(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not can_manage(request.user):
            raise PermissionDenied("Only the owner or the accountant manages shareholders.")
        return view(request, *args, **kwargs)

    return wrapped


def _date(raw):
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def _errors(exc):
    return "; ".join(getattr(exc, "messages", None) or [str(exc)])


def _cashboxes():
    return entity_scope.cashboxes(Cashbox.objects).filter(active=True).order_by("name_ar")


def _context(request, **extra):
    lang = _lang(request)
    context = {"lang": lang, "dir": "ltr" if lang == "en" else "rtl", "words": WORDS[lang], "section": "shareholders", "page_title": WORDS[lang]["title"]}
    context.update(extra)
    return context


def _record(request, words):
    data = request.POST
    shareholder = Shareholder.objects.filter(pk=data.get("shareholder") or None, active=True).first()
    cashbox = _cashboxes().filter(pk=data.get("cashbox") or None).first()
    when = _date(data.get("withdrawal_date"))
    if when is None:
        raise ValidationError(words["bad_date"])
    try:
        amount = Decimal((data.get("amount") or "").strip())
    except InvalidOperation:
        raise ValidationError(words["bad_amount"])
    return record_withdrawal(shareholder=shareholder, cashbox=cashbox, amount=amount, withdrawal_date=when, user=request.user, note=data.get("note", ""))


@owner_only
def index(request):
    lang = _lang(request)
    words = WORDS[lang]
    if request.method == "POST":
        try:
            if request.POST.get("action") == "add":
                add_shareholder(request.POST.get("name"), request.user, phone=request.POST.get("phone", ""), notes=request.POST.get("notes", ""))
                messages.success(request, words["added"])
            else:
                withdrawal = _record(request, words)
                messages.success(request, words["saved"].format(number=withdrawal.number))
        except (ValidationError, PermissionDenied) as exc:
            messages.error(request, _errors(exc))
        return redirect(f"/shareholders/?lang={lang}")
    shareholders = [{"shareholder": s, "total": total(withdrawals(s))} for s in Shareholder.objects.filter(active=True)]
    return render(request, "shareholders/index.html", _context(request, shareholders=shareholders, cashboxes=_cashboxes(), today=timezone.localdate(),
                                                                  grand_total=total(withdrawals())))


@owner_only
def shareholder_statement(request, pk):
    shareholder = get_object_or_404(Shareholder, pk=pk)
    date_from, date_to = _date(request.GET.get("from")), _date(request.GET.get("to"))
    data = statement(shareholder, date_from, date_to)
    template = "shareholders/statement_print.html" if request.GET.get("print") == "1" else "shareholders/statement.html"
    return render(request, template, _context(request, shareholder=shareholder, data=data, date_from=date_from, date_to=date_to,
                                              company=company_details(), printed_by=display_name(request.user)))


@owner_only
def withdrawal_cancel(request, pk):
    lang = _lang(request)
    words = WORDS[lang]
    withdrawal = get_object_or_404(entity_scope.scope(ShareholderWithdrawal.objects, "cashbox__entity"), pk=pk)
    back = f"/shareholders/{withdrawal.shareholder_id}/?lang={lang}"
    if request.method != "POST":
        return redirect(back)
    reason = (request.POST.get("reason") or "").strip()
    if not reason:
        messages.error(request, words["need_reason"])
        return redirect(back)
    try:
        cancel_withdrawal(withdrawal.pk, reversal_date=timezone.localdate(), reason=reason, user=request.user)
    except (ValidationError, PermissionDenied) as exc:
        messages.error(request, _errors(exc))
    else:
        messages.success(request, words["cancelled_ok"])
    return redirect(back)
