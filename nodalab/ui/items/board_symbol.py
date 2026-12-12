"""Original schematic artwork for the header-based development boards."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPen

from nodalab.ui.style import COLORS, PIN_RADIUS, _qfont


def _signal(pin):
    name = pin['name'].removeprefix('ICSP ')
    functions = pin.get('functions', ())
    if name.startswith('GP') and 'adc_channel' in pin:
        return f"{name}/A{pin['adc_channel']}"
    if name.startswith(('D', 'A')) and name[1:].isdigit():
        extra = next((f for f in functions if f in ('SDA', 'SCL', 'MISO', 'MOSI', 'SCK', 'SS')
                      or f.startswith(('RX', 'TX'))), None)
        if name.startswith('D') and 'adc_channel' in pin:
            extra = next((a for a in pin.get('aliases', ()) if a.startswith('A')), extra)
        name += '/' + extra if extra else ''
        if 'pwm' in functions:
            name = '~' + name
    return name


def draw_board(item, p, wire, rect, layout):
    style = layout['style']
    pico = style == 'pico'
    narrow = style in ('pico', 'mini')
    half = rect.width() / 2
    top, bottom = rect.top(), rect.bottom()
    mask = {'dip': '#124965', 'mini': '#163c60', 'max': '#103953',
            'usb': '#135664', 'pico': '#145443'}[style]
    center = Qt.AlignmentFlag.AlignCenter
    white, gold = '#eff9f6', '#eac38b'

    def box(x, y, w, h, fill, border, radius=2):
        p.setBrush(QColor(fill))
        p.setPen(QPen(QColor(border), 1))
        p.drawRoundedRect(QRectF(x, y, w, h), radius, radius)

    def text(area, label, size=10, color=white, align=center):
        font = QFont(_qfont('Menlo', 9, QFont.Weight.Bold))
        font.setPixelSize(size)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(area, align, label)

    def caption(y, title, size=10, color=white):
        text(QRectF(-48, y - 9, 96, 18), title, size, color)

    p.save()
    p.setPen(QPen(QColor(COLORS['comp_sel'] if item.isSelected() else '#76aaa9'), 3 if item.isSelected() else 1))
    p.setBrush(QColor(mask))
    p.drawRoundedRect(rect, 10, 10)
    caption(top - 12, item.name, 11, COLORS['text'])
    # USB receptacle, reset / boot switch and decoupling components.
    w = 44 if style in ('dip', 'max') else 30
    box(-w/2, top-2, w, w*.72, '#abbec5', '#dbe6e8', 3)
    box(-w/2+4, top+2, w-8, 6, '#17212b', '#677985')
    for x in (-8, 3):
        box(x, top+12, 5, 5, '#768995', '#768995', 1)
    switch = top + 47
    box(-10, switch-8, 20, 16, '#acb9bc', '#ccd6db')
    p.setBrush(QColor('#242c33'))
    p.drawEllipse(QPointF(0, switch), 5, 5)
    caption(switch+17, 'BOOTSEL' if pico else 'RESET', 8)
    if not narrow:
        box(-half+29, top-1, 35, 40, '#121b26', '#6f8694', 3)
        box(-half+32, top+3, 29, 5, '#394855', '#647485')
    label, chip = {'dip': ('CORE', '328P'), 'mini': ('MINI', '328P'),
                   'usb': ('USB', '32U4'), 'max': ('MAX', '2560'),
                   'pico': ('RP2040', 'M0+')}[style]
    caption(top+89, label, 13)
    caption(top+105, '3V3' if pico else '5V · 16MHz', 9, gold)
    cy = top + (233 if style == 'max' else 184)
    dip = style == 'dip'
    width = 38 if dip or narrow else 76 if style == 'max' else 54
    height = 112 if dip else width
    for side in (-1, 1):
        for j in range(14 if dip else 10):
            delta = (j-6.5)*8 if dip else (j-4.5)*width/11
            box(side*(width/2+3)-3, cy+delta-1, 6, 2, '#bbcccf', '#bbcccf', 0)
            if not dip:
                box(delta-1, cy+side*(height/2+3)-3, 2, 6, '#bbcccf', '#bbcccf', 0)
    box(-width/2, cy-height/2, width, height, '#131f2a', '#627787', 3)
    p.setBrush(QColor('#9cb0ba'))
    p.drawEllipse(QPointF(-width/2+6, cy-height/2+6), 2, 2)
    caption(cy, chip, 10)
    for x in (-16, 0, 16):
        box(x-4, cy+height/2+21, 8, 14, '#bea482', '#d7cdc2', 1)
        box(x-4, cy+height/2+24, 8, 8, '#897459', '#897459', 1)
    if style == 'max':
        caption(top+365, '4 UART', 11)
        caption(top+384, '16 ADC', 11)
        caption(bottom-428, 'D22 – D53', 10, gold)
    if not pico:
        caption(bottom-62, 'ICSP', 9, gold)
        box(-14, bottom-52, 28, 39, '#12202a', '#61818c')
        for x in (-6, 6):
            for y in (20, 32, 44):
                box(x-2, bottom-y-2, 4, 4, gold, gold, 0)
    else:
        caption(bottom-28, 'SWD', 9, gold)
        for x in (-11, 0, 11):
            box(x-3, bottom-14, 6, 6, '#102725', gold, 3)

    for pin, pt in zip(item._external_board_pins(), item._external_board_pin_positions()):
        left = pt.x() < 0
        sign = -1 if left else 1
        y = pt.y()
        x = sign * (half-10)
        p.setPen(wire)
        p.drawLine(pt, QPointF(x, y))
        p.setBrush(QColor(COLORS['pin']))
        p.setPen(QColor(COLORS['pin']))
        p.drawEllipse(pt, PIN_RADIUS, PIN_RADIUS)
        box(x-5, y-5, 10, 10, '#11202b', gold, 5 if pico else 1)
        kind = pin.get('kind', '')
        color = ('#ffbcaa' if kind.startswith('power') else gold if 'ground' in kind
                 else '#95f0df' if 'adc_channel' in pin else white)
        align = Qt.AlignmentFlag.AlignLeft if left else Qt.AlignmentFlag.AlignRight
        area = QRectF(-half+20 if left else 30, y-8, half-50, 16)
        name = _signal(pin)
        if pico:
            number = str(pin['number'])
            name = number + ' ' + name if left else name + ' ' + number
        text(area, name, min(11, int(area.width() / (.64 * len(name)))), color,
             align | Qt.AlignmentFlag.AlignVCenter)
    p.restore()
