"""Native print panels for Qt-rendered documents."""
import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
from PyQt6.QtWidgets import QDialog, QMessageBox


_RenderVariant = ctypes.CFUNCTYPE(ctypes.c_bool, ctypes.c_int32)


@lru_cache(maxsize=1)
def _mac_print():
    if getattr(sys, 'frozen', False):
        path = Path(sys.executable).parent.parent / 'Frameworks' / 'libnodalab_print.dylib'
        library = ctypes.CDLL(str(path))
    else:
        source = Path(__file__).resolve().parents[2] / 'scripts' / 'macos_print.swift'
        with TemporaryDirectory(prefix='nodalab-print-build-') as folder:
            path = Path(folder) / 'libnodalab_print.dylib'
            subprocess.run(['xcrun', 'swiftc', '-module-cache-path', folder,
                            '-emit-library', str(source), '-o', str(path)],
                           capture_output=True, check=True)
            library = ctypes.CDLL(str(path))
    function = library.nodalab_print_pdf
    function.argtypes = [ctypes.c_char_p, ctypes.c_char_p,
                         ctypes.c_double, ctypes.c_double, ctypes.c_bool,
                         ctypes.c_int32, ctypes.c_char_p, _RenderVariant]
    function.restype = ctypes.c_bool
    return function


def print_document(parent, printer, render, title, *, actual_size=False, pdf_layout=None,
                   page_count=1, copper_options=0):
    try:
        if sys.platform == 'darwin':
            paper = printer.pageLayout().fullRectPoints()
            with TemporaryDirectory(prefix='nodalab-print-') as folder:
                layout = pdf_layout or printer.pageLayout()
                printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                printer.setPageLayout(layout)
                printer.setFullPage(True)
                rendered = set()
                failure = None

                @_RenderVariant
                def render_variant(options):
                    nonlocal failure
                    if options in rendered:
                        return True
                    try:
                        printer.setOutputFileName(os.path.join(folder, f'{options}.pdf'))
                        if actual_size:
                            render(printer, options)
                        else:
                            render(printer)
                        rendered.add(options)
                        return True
                    except Exception as error:
                        # A Python exception must not cross the AppKit callback.
                        failure = error
                        return False

                labels = {text: QCoreApplication.translate('Printing', text) for text in (
                    'Print Preview', 'Previous Page', 'Next Page', 'Zoom Out', 'Zoom In',
                    'Fit Page', 'Copper layer', 'Mirror horizontally', 'Include board outline',
                )}
                opened = render_variant(copper_options) and _mac_print()(
                    os.fsencode(folder), title.encode(), paper.width(), paper.height(),
                    actual_size, copper_options, json.dumps(labels).encode(), render_variant)
                if failure is not None:
                    raise RuntimeError(str(failure))
                if not opened:
                    raise RuntimeError(QCoreApplication.translate('Printing', 'Could not open the print panel.'))
        else:
            printer.setDocName(title)
            dialog = QPrintDialog(printer, parent)
            dialog.setMinMax(1, page_count)
            dialog.setFromTo(1, page_count)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                if actual_size:
                    render(printer, copper_options)
                else:
                    render(printer)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        QMessageBox.warning(parent, QCoreApplication.translate('Printing', 'Could not print'),
                            str(error))
