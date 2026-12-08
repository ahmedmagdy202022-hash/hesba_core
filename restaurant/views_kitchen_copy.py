"""R-BUTCHER-001: «نسخة المطبخ», the page that says which dishes go to the kitchen and whether the counter prints by itself.

Seen with the invoices' view right, changed with ``master_data.manage_items`` (the same two rights as the kitchen stations'
setup). It edits the three settings of ``restaurant.kitchen_copy`` and nothing else: no item, price, stock or posting is touched.
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.urls import reverse

from permissions.decorators import require_permission
from permissions.services import user_has_permission

from . import kitchen_copy
from .views import TABLES, VIEW, _base, _lang, _menu

KC_WORDS = {
    "ar": {
        "title": "نسخة المطبخ",
        "intro": "اختار الأصناف اللي بتطلع لها نسخة مطبخ. الصنف اللي مش متعلّم بيتحسب ويتباع عادي، بس مش بيظهر في تذكرة المطبخ ولا في شاشة المطبخ.",
        "dish": "الصنف", "category": "الفئة", "goes": "يطلع نسخة مطبخ", "none_items": "مفيش أصناف في المنيو لسه.",
        "printing": "الطباعة", "auto_kitchen": "اطبع تذكرة المطبخ لوحدها بعد «ادفع وابعت للمطبخ»",
        "auto_receipt": "اطبع الإيصال لوحده كمان",
        "kiosk": "علشان الطباعة تتم من غير نافذة الطباعة، افتح كروم بالأمر --kiosk-printing.",
        "save": "حفظ", "saved": "اتحفظت إعدادات نسخة المطبخ.", "back": "الطاولات", "view_only": "تقدر تشوف الإعدادات بس. التغيير للي عنده صلاحية إدارة الأصناف.",
        "off_count": "{n} صنف من غير نسخة مطبخ.",
    },
    "en": {
        "title": "Kitchen copy",
        "intro": "Choose which dishes get a kitchen copy. An unticked dish is counted and sold as usual, but it is left off the kitchen ticket and the kitchen screen.",
        "dish": "Dish", "category": "Category", "goes": "Gets a kitchen copy", "none_items": "The menu has no items yet.",
        "printing": "Printing", "auto_kitchen": "Print the kitchen ticket by itself after “Pay & send to kitchen”",
        "auto_receipt": "Print the receipt by itself too",
        "kiosk": "To print without the print dialog, open Chrome with --kiosk-printing.",
        "save": "Save", "saved": "Kitchen copy settings saved.", "back": "Tables", "view_only": "You can see the settings only. Changing them needs the right to manage items.",
        "off_count": "{n} dishes without a kitchen copy.",
    },
}


@require_permission(VIEW)
def setup(request):
    lang = _lang(request)
    words = KC_WORDS[lang]
    items, _categories = _menu()
    items = list(items)
    can_edit = user_has_permission(request.user, TABLES)
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied("Changing the kitchen copy needs master_data.manage_items.")
        shown = {int(one) for one in request.POST.getlist("shown") if one.isdigit()}
        goes = {int(one) for one in request.POST.getlist("kitchen") if one.isdigit()}
        # what the page lists is decided by what it sent; an item it did not list (switched off since) keeps its setting
        off = (kitchen_copy.no_kitchen_ids() - shown) | (shown - goes)
        kitchen_copy.save(off, request.POST.get("auto_kitchen") == "on", request.POST.get("auto_receipt") == "on", request.user)
        messages.success(request, words["saved"])
        return redirect(f"{reverse('restaurant:kitchen_copy')}?lang={lang}")
    off = kitchen_copy.no_kitchen_ids()
    rows = [{"item": item, "goes": item.pk not in off,
             "category": (item.category.name_en if lang == "en" and item.category.name_en else item.category.name_ar) if item.category_id else ""} for item in items]
    count = sum(1 for row in rows if not row["goes"])
    return render(request, "restaurant/kitchen_copy.html", _base(request, page_title=words["title"], kw=words, rows=rows, can_edit=can_edit,
                                                                 auto_kitchen=kitchen_copy.auto_print_kitchen(), auto_receipt=kitchen_copy.auto_print_receipt(),
                                                                 off_text=words["off_count"].format(n=count) if count else ""))
