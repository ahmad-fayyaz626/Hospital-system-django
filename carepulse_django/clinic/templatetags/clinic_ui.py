from django import template
from django.utils.html import format_html
from django.utils.safestring import mark_safe

register = template.Library()

# Trusted icon paths carried over from the original PHP navigation.
ICONS = {'arrow': '<path d="M4 12h16m-6-6 6 6-6 6"/>',
 'baby': '<circle cx="12" cy="13" r="8.5"/><path d="M12 5c3 2 4-1 2-3M8 '
         '12h.1m7.8 0h.1m-7 4q3 3 6 0"/>',
 'bone': '<path d="M5 15 15 5a3 3 0 1 1 6 1 3 3 0 0 1-3 4L9 19a3 3 0 1 1-6-1 3 '
         '3 0 0 1 2-3Z"/>',
 'brain': '<path d="M12 5a3 3 0 0 0-6-1 4 4 0 0 0-2 7 4 4 0 0 0 2 7 3 3 0 0 0 '
          '6 1V5Zm0 0a3 3 0 0 1 6-1 4 4 0 0 1 2 7 4 4 0 0 1-2 7 3 3 0 0 1-6 '
          '1M7 8l2 2m8 4-2 2"/>',
 'calendar': '<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 '
             '3v4m10-4v4M3 10h18m-13 5h3"/>',
 'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
 'close': '<path d="m6 6 12 12M18 6 6 18"/>',
 'down': '<path d="m6 9 6 6 6-6"/>',
 'eye': '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle '
        'cx="12" cy="12" r="3"/>',
 'heart': '<path d="M20 5c-3-2-6-1-8 2-2-3-5-4-8-2-4 4-1 9 8 16 9-7 12-12 '
          '8-16Z"/>',
 'layers': '<path d="m3 8 9-5 9 5-9 5-9-5Zm0 5 9 5 9-5M3 17l9 5 9-5"/>',
 'mail': '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m4 7 8 6 '
         '8-6"/>',
 'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>',
 'message': '<path d="M21 12a9 9 0 0 1-13 8l-5 1 1-5a9 9 0 1 1 17-4Z"/><path '
            'd="M8 10h8m-8 4h5"/>',
 'phone': '<path d="m6 3 3 4-2 3c2 3 4 5 7 7l3-2 4 3-1 3C11 22 2 13 3 5Z"/>',
 'pin': '<path d="M20 10c0 5-8 11-8 11S4 15 4 10a8 8 0 1 1 16 0Z"/><circle '
        'cx="12" cy="10" r="2.5"/>',
 'pulse': '<path d="M2 12h5l3-8 4 16 3-8h5"/>',
 'search': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
 'stethoscope': '<path d="M3 3v5a5 5 0 0 0 10 0V3m-10 0h2m6 0h2M8 13v2a5 5 0 0 '
                '0 10 0v-2"/><circle cx="18" cy="10" r="3"/>',
 'tooth': '<path d="M12 5c-2-2-5-3-7-1s-1 7 1 10c1 3 1 7 3 7s1-7 3-7 1 7 3 7 '
          '2-4 3-7c2-3 3-8 1-10s-5-1-7 1Z"/>',
 'user': '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
 'video': '<rect x="2" y="5" width="14" height="14" rx="3"/><path d="m16 10 '
          '6-4v12l-6-4"/>'}

SPECIALTY_ICONS = {
    "Cardiology": "heart", "Dentistry": "tooth", "Dermatology": "layers",
    "Neurology": "brain", "Ophthalmology": "eye", "Orthopedics": "bone", "Pediatrics": "baby",
}
ICONS["check"] = '<path d="m5 12 4 4L19 6"/>'
ICONS["plus"] = '<path d="M12 5v14M5 12h14"/>'


@register.simple_tag
def icon(name):
    path = ICONS.get(SPECIALTY_ICONS.get(name, name), ICONS["stethoscope"])
    return format_html(
        '<svg class="clinic-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24" '
        'fill="none" stroke="currentColor" stroke-width="1.7" '
        'stroke-linecap="round" stroke-linejoin="round">{}</svg>',
        mark_safe(path),
    )


@register.simple_tag(takes_context=True)
def page_query(context, number):
    query = context["request"].GET.copy()
    query["page"] = number
    return "?" + query.urlencode()
