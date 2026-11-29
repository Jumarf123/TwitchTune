"""Expose legacy settings and auxiliary dialogs through web controls."""
from PySide6.QtCore import QObject, Qt, QEvent
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import (
    QApplication, QAbstractButton, QAbstractSpinBox, QComboBox, QDialog,
    QDialogButtonBox, QFileDialog, QGroupBox, QInputDialog, QLabel, QLineEdit,
    QListWidget, QMessageBox, QPlainTextEdit, QProgressBar, QScrollArea, QSlider,
    QSplitter, QStackedWidget, QTabWidget, QTextEdit, QTreeWidget,
)


def label_text(widget):
    text = widget.text()
    if widget.textFormat() == Qt.PlainText or '<' not in text:
        return text
    document = QTextDocument()
    document.setHtml(text)
    return document.toPlainText()


class DialogProjection(QObject):
    def __init__(self, excluded=()):
        super().__init__()
        self.excluded = excluded
        self.dialogs = []
        self.controls = {}
        self.sequence = 0

    def eventFilter(self, widget, event):
        if isinstance(widget, QDialog) and not isinstance(widget, QFileDialog):
            if event.type() in (QEvent.Polish, QEvent.Show):
                widget.setAttribute(Qt.WA_DontShowOnScreen)
            if event.type() == QEvent.Show:
                if widget in self.dialogs:
                    self.dialogs.remove(widget)
                self.dialogs.append(widget)
            elif event.type() in (QEvent.Hide, QEvent.Close) and widget in self.dialogs:
                self.dialogs.remove(widget)
        return False

    def active(self):
        while self.dialogs:
            dialog = self.dialogs[-1]
            try:
                if dialog.isVisible():
                    return dialog
            except RuntimeError:
                pass
            self.dialogs.pop()
        return None

    def identify(self, widget):
        key = widget.property('_twitchtuneWebControl')
        if not key:
            self.sequence += 1
            key = str(self.sequence)
            widget.setProperty('_twitchtuneWebControl', key)
        self.controls[key] = widget
        return key

    def snapshot(self, settings):
        self.controls.clear()
        setting_nodes = self.widget(settings, root=True) if settings is not None else None
        active = self.active()
        dialog = None
        if active:
            dialog = {'id': self.identify(active), 'title': active.windowTitle(),
                      'body': self.dialog_body(active)}
        return setting_nodes, dialog

    def dialog_body(self, dialog):
        if isinstance(dialog, QMessageBox):
            labels = {QMessageBox.Yes: 'Да', QMessageBox.No: 'Нет'}
            buttons = []
            for button in dialog.buttons():
                node = self.widget(button, root=True)
                node['label'] = labels.get(dialog.standardButton(button), node['label'])
                buttons.append(node)
            return [
                {'type': 'text', 'text': dialog.text()},
                *([{'type': 'text', 'text': dialog.informativeText()}] if dialog.informativeText() else []),
                *([{'type': 'text', 'text': dialog.detailedText()}] if dialog.detailedText() else []),
                {'type': 'row', 'children': buttons},
            ]
        if isinstance(dialog, QInputDialog):
            kind = dialog.inputMode()
            field_type = 'number' if kind != QInputDialog.TextInput else 'input'
            data = {'id': self.identify(dialog), 'type': field_type,
                    'label': dialog.labelText(), 'value': dialog.textValue()}
            if kind == QInputDialog.IntInput:
                data.update(value=dialog.intValue(), min=dialog.intMinimum(), max=dialog.intMaximum())
            if kind == QInputDialog.DoubleInput:
                data.update(value=dialog.doubleValue(), min=dialog.doubleMinimum(), max=dialog.doubleMaximum(), step='any')
            if kind == QInputDialog.TextInput and dialog.textEchoMode() != QLineEdit.Normal:
                data.update(value='', password=True)
            if kind == QInputDialog.TextInput and dialog.comboBoxItems():
                options = dialog.comboBoxItems()
                data.update(type='select', options=options, value=options.index(dialog.textValue()) if dialog.textValue() in options else 0)
            key = data['id']
            return [data, {'type': 'row', 'children': [
                {'type': 'button', 'id': key, 'op': 'accept', 'label': dialog.okButtonText() or 'OK'},
                {'type': 'button', 'id': key, 'op': 'reject', 'label': dialog.cancelButtonText() or 'Отмена'},
            ]}]
        body = self.widget(dialog, root=True)
        return [body] if body else []

    def layout(self, layout):
        children = []
        for index in range(layout.count()):
            item = layout.itemAt(index)
            child = self.widget(item.widget()) if item.widget() else self.layout(item.layout()) if item.layout() else None
            if child:
                children.append(child)
        if not children:
            return None
        direction = getattr(layout, 'direction', lambda: None)()
        horizontal = direction in (getattr(layout, 'LeftToRight', -1), getattr(layout, 'RightToLeft', -2))
        return {'type': 'row' if horizontal else 'stack', 'children': children}

    def widget(self, widget, *, root=False):
        if not root and (widget in self.excluded or widget.isHidden()):
            return None
        label = widget.accessibleName() or widget.toolTip()
        base = {'id': self.identify(widget), 'disabled': not widget.isEnabled()}
        if isinstance(widget, QLabel):
            value = label_text(widget)
            return dict(base, type='text', text=value) if value else None
        if isinstance(widget, QAbstractButton):
            return dict(base, type='button', label=widget.text() or label or 'Открыть',
                        toggle=widget.isCheckable(), checked=widget.isChecked(),
                        primary=widget.objectName() == 'primary')
        if isinstance(widget, QLineEdit):
            password = widget.echoMode() != QLineEdit.Normal
            return dict(base, type='input', label=label or widget.placeholderText(),
                        placeholder=widget.placeholderText(), value='' if password else widget.text(),
                        password=password, readOnly=widget.isReadOnly(), maxLength=widget.maxLength())
        if isinstance(widget, (QPlainTextEdit, QTextEdit)):
            return dict(base, type='textarea', label=label, value=widget.toPlainText(),
                        placeholder=widget.placeholderText(), readOnly=widget.isReadOnly())
        if isinstance(widget, QComboBox):
            return dict(base, type='select', label=label, value=widget.currentIndex(),
                        options=[widget.itemText(i) for i in range(widget.count())])
        if isinstance(widget, QAbstractSpinBox) and hasattr(widget, 'value'):
            return dict(base, type='number', label=label, value=widget.value(),
                        min=widget.minimum(), max=widget.maximum(), step=widget.singleStep(),
                        suffix=widget.suffix() if hasattr(widget, 'suffix') else '')
        if isinstance(widget, QSlider):
            return dict(base, type='range', label=label, value=widget.value(),
                        min=widget.minimum(), max=widget.maximum(), step=widget.singleStep())
        if isinstance(widget, QProgressBar):
            return dict(base, type='progress', label=label, value=widget.value(), max=widget.maximum())
        if isinstance(widget, QListWidget):
            entries = [{'label': widget.item(i).text(),
                        'disabled': not bool(widget.item(i).flags() & Qt.ItemIsEnabled)}
                       for i in range(min(widget.count(), 600))]
            return dict(base, type='list', label=label, value=widget.currentRow(), options=entries)
        if isinstance(widget, QTreeWidget):
            entries = []
            for i in range(min(widget.topLevelItemCount(), 600)):
                item = widget.topLevelItem(i)
                checkable = item.data(0, Qt.CheckStateRole) is not None
                entries.append({'label': ' · '.join(item.text(c) for c in range(item.columnCount())),
                                'checkable': checkable, 'checked': checkable and item.checkState(0) == Qt.Checked})
            return dict(base, type='list', label=label, options=entries,
                        value=widget.indexOfTopLevelItem(widget.currentItem()) if widget.currentItem() else -1)
        if isinstance(widget, QDialogButtonBox):
            return {'type': 'row', 'children': [self.widget(button, root=True) for button in widget.buttons()]}
        if isinstance(widget, QTabWidget):
            current = widget.currentWidget()
            return dict(base, type='tabs', label=label, value=widget.currentIndex(),
                        options=[widget.tabText(i) for i in range(widget.count())],
                        children=[self.widget(current, root=True)] if current else [])
        if isinstance(widget, QStackedWidget):
            return self.widget(widget.currentWidget(), root=True) if widget.currentWidget() else None
        if isinstance(widget, QScrollArea):
            return self.widget(widget.widget(), root=True) if widget.widget() else None
        if isinstance(widget, QSplitter):
            return {'type': 'row', 'children': [self.widget(widget.widget(i)) for i in range(widget.count())]}
        if widget.layout():
            body = self.layout(widget.layout())
            if isinstance(widget, QGroupBox) and body:
                return dict(base, type='group', label=widget.title(), children=[body])
            return body
        return None

    def handle(self, key, operation, value):
        widget = self.controls.get(str(key))
        if not widget or not widget.isEnabled():
            raise ValueError('Эта панель уже закрылась. Открой её снова.')
        active = self.active()
        if active and widget is not active and not active.isAncestorOf(widget):
            raise ValueError('Сначала закрой открытый диалог.')
        if isinstance(widget, QDialog) and operation in ('accept', 'reject'):
            getattr(widget, operation)()
        elif isinstance(widget, QInputDialog) and operation == 'set':
            mode = widget.inputMode()
            if mode == QInputDialog.IntInput:
                widget.setIntValue(int(value))
            elif mode == QInputDialog.DoubleInput:
                widget.setDoubleValue(float(value))
            elif widget.comboBoxItems():
                widget.setTextValue(widget.comboBoxItems()[int(value)])
            else:
                widget.setTextValue(str(value))
        elif isinstance(widget, QAbstractButton) and operation == 'click':
            widget.click()
        elif isinstance(widget, QInputDialog) and operation == 'enter':
            widget.accept()
        elif isinstance(widget, QLineEdit) and operation == 'enter':
            widget.returnPressed.emit()
        elif isinstance(widget, (QAbstractSpinBox, QSlider)) and operation == 'enter':
            if isinstance(widget, QAbstractSpinBox):
                widget.interpretText()
        elif isinstance(widget, QLineEdit) and operation == 'set' and not widget.isReadOnly():
            widget.setText(str(value))
            widget.textEdited.emit(widget.text())
        elif isinstance(widget, (QPlainTextEdit, QTextEdit)) and operation == 'set' and not widget.isReadOnly():
            widget.setPlainText(str(value))
        elif isinstance(widget, (QAbstractSpinBox, QSlider)) and operation == 'set':
            widget.setValue(float(value) if isinstance(widget.value(), float) else int(value))
        elif isinstance(widget, (QComboBox, QTabWidget)) and operation == 'set' and 0 <= int(value) < widget.count():
            index = int(value)
            widget.setCurrentIndex(index)
            if isinstance(widget, QComboBox):
                widget.activated.emit(index)
        elif isinstance(widget, QListWidget) and operation in ('select', 'activate') and 0 <= int(value) < widget.count():
            index = int(value)
            item = widget.item(index)
            if not item.flags() & Qt.ItemIsEnabled:
                return
            widget.setCurrentRow(index)
            if operation == 'activate':
                widget.itemDoubleClicked.emit(item)
            else:
                widget.itemClicked.emit(item)
        elif isinstance(widget, QTreeWidget) and operation == 'check':
            index = int(value['index'])
            item = widget.topLevelItem(index) if 0 <= index < widget.topLevelItemCount() else None
            if item and item.data(0, Qt.CheckStateRole) is not None:
                item.setCheckState(0, Qt.Checked if value['checked'] else Qt.Unchecked)
                widget.setCurrentItem(item)
        elif isinstance(widget, QTreeWidget) and operation in ('select', 'activate') and 0 <= int(value) < widget.topLevelItemCount():
            item = widget.topLevelItem(int(value))
            widget.setCurrentItem(item)
            if operation == 'activate':
                widget.itemDoubleClicked.emit(item, 0)
            else:
                widget.itemClicked.emit(item, 0)
        else:
            raise ValueError('Действие недоступно.')
