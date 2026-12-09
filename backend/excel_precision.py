"""Preserve available decimal digits instead of applying screen formatting."""
from decimal import Decimal, InvalidOperation
from numbers import Real


def precision_width(value):
    number = Decimal(str(value))
    if not number.is_finite():
        return 10
    literal = format(number, 'f')
    return min(48, max(10, len(literal) + 2))


def precise_cell(cell):
    value = cell.value
    if isinstance(value, bool) or not isinstance(value, (Real, Decimal)):
        return
    literal = str(value)
    try:
        number = Decimal(literal)
    except InvalidOperation:
        return
    if not number.is_finite():
        return
    digits = ''.join(str(digit) for digit in number.as_tuple().digits).rstrip('0')
    places = max(0, -number.as_tuple().exponent)
    # Excel numeric cells retain at most 15 significant decimal digits. A text
    # cell is preferable to silently changing the last digits of a source value.
    if len(digits) > 15 or places > 30:
        cell.value = format(number, 'f')
        cell.data_type = 's'
        cell.number_format = '@'
    else:
        cell.number_format = '0' + ('.' + '#' * places if places else '')


def precise_workbook(book):
    """Use before saving normal workbooks; streaming writers use precise_cell."""
    for sheet in book:
        for row in sheet:
            for cell in row:
                value = cell.value
                precise_cell(cell)
                if isinstance(value, (Real, Decimal)) and not isinstance(value, bool):
                    dimension = sheet.column_dimensions[cell.column_letter]
                    dimension.width = max(dimension.width or 0, precision_width(value))
