# 2022-2024 Marc Schubert <schubert.mc.ai@gmail.com>

from anki import hooks
from anki.collection import OpChanges, SearchNode
from anki.errors import NotFoundError
from aqt import mw
from aqt.operations import CollectionOp, QueryOp
from aqt.qt import *
from aqt import gui_hooks
from aqt.utils import askUser, tooltip
import os
import json
import sys
import traceback

from dataclasses import replace

from . import colorize, embeddings, palette, regroup

from PyQt6.QtWidgets import (QApplication, QWidget, QPushButton, QMainWindow, QTextEdit,
                             QTableWidget, QTableWidgetItem, QVBoxLayout, QHBoxLayout,
                             QInputDialog, QColorDialog, QDialog, QLabel, QLineEdit, 
                             QMessageBox, QComboBox, QAbstractItemView)
from PyQt6.QtGui import QColor, QKeySequence
from PyQt6.QtCore import Qt, pyqtSignal

addon_folder = os.path.dirname(__file__)

def _normalize_group_value(value):
    """Group values are {"color": str, "bold": bool}. Accepts a legacy bare
    colour string (from before per-group bold) and upgrades it."""
    if isinstance(value, dict):
        return {"color": value.get("color", ""), "bold": bool(value.get("bold", False))}
    return {"color": value or "", "bold": False}


def _normalize_config(data):
    """Return config in the normalized form:

        {"groups": {group_name: {"color": str, "bold": bool}, ...},
         "entries": [{"word": ..., "group": ...}, ...]}

    Transparently migrates older formats:
      * the flat list ([{"word", "group", "color"}, ...]) where colour was
        duplicated on every entry; and
      * groups whose value was a bare colour string (before per-group bold).
    """
    if isinstance(data, dict) and "entries" in data:
        groups = {str(k): _normalize_group_value(v)
                  for k, v in data.get("groups", {}).items()}
        entries = [
            {"word": e.get("word", ""), "group": e.get("group", "")}
            for e in data.get("entries", [])
        ]
        return {"groups": groups, "entries": entries}

    # Legacy format: a flat list with a colour on each entry.
    if isinstance(data, list):
        groups = {}
        entries = []
        for e in data:
            group = e.get("group", "")
            color = e.get("color", "")
            if group and color and group not in groups:
                groups[group] = {"color": color, "bold": False}
            entries.append({"word": e.get("word", ""), "group": group})
        return {"groups": groups, "entries": entries}

    return {"groups": {}, "entries": []}


def read_config():
    filepath = os.path.join(addon_folder, "user_files", "config.json")
    try:
        with open(filepath) as file:
            data = json.load(file)
    except FileNotFoundError:
        # Fresh install: no words yet. config.json is created by the first save.
        data = {}
    return _normalize_config(data)


def write_config(config):
    filepath = os.path.join(addon_folder, "user_files", "config.json")
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    config = _normalize_config(config)
    with open(filepath, "w") as file:
        file.write(json.dumps(config))
    try:
        sync_stylesheet(config["groups"])  # new colours reach every note through the shared stylesheet
    except Exception as error:  # never lose a save over the stylesheet; it is rewritten at the next start
        print("Color Coding Groups: could not update the stylesheet:", error)
    return 0


def group_color(groups, name):
    """Colour string for a group ('' if unknown)."""
    g = groups.get(name)
    return g.get("color", "") if isinstance(g, dict) else (g or "")


def group_bold(groups, name):
    """Whether a group renders its words bold."""
    g = groups.get(name)
    return bool(g.get("bold", False)) if isinstance(g, dict) else False


def write_settings(settings):
    filepath = os.path.join(addon_folder,"user_files", "settings.json")
    os.makedirs(os.path.dirname(filepath), exist_ok=True)
    with open(filepath, "w") as file:
        json.dump(settings, file)
    try:
        os.chmod(filepath, 0o600)  # it can hold an API key (see SUGGESTIONS_KEY): readable by this user only
    except OSError:
        pass

def read_settings():
    filepath = os.path.join(addon_folder,"user_files", "settings.json")
    if os.path.exists(filepath):
        with open(filepath) as file:
            return json.load(file)
    return {}


def get_groups():
    """Return the {group_name: {"color", "bold"}} map."""
    return read_config()["groups"]


def assign_word_to_group(word, group, color=None, bold=None):
    """Add (or re-assign) a word to a group.

    A group that does not exist yet is created with the given colour/bold. For
    an existing group its style is only changed when color/bold are explicitly
    provided (so re-tagging a word doesn't clobber the group's look).

    An existing entry for exactly the same word is updated in place instead of
    creating a duplicate. Words are compared as written: matching is smart-case
    (see colorize.is_case_sensitive), so "from" (any case) and "FROM" (only that
    case) are different entries. Runs of whitespace count as one space ("output\\n  token" is "output token"),
    which is also how the word is stored.
    """
    word = colorize.squash_space(word.strip())
    config = read_config()
    existing = config["groups"].get(group)
    if existing is None:
        config["groups"][group] = {"color": color or "#ffffff", "bold": bool(bold)}
    else:
        if color is not None:
            existing["color"] = color
        if bold is not None:
            existing["bold"] = bool(bold)
    found = False
    for entry in config["entries"]:
        if colorize.squash_space(entry.get("word", "")) == word:
            entry["group"] = group
            found = True
    if not found:
        config["entries"].append({"word": word, "group": group})
    write_config(config)


# --- The shared stylesheet -------------------------------------------------------------------------------------
#
# A coloured word is stored as <span class="ColorCoding" data-name="…" data-group="…">…</span> with no colour of its
# own. The colours come from one stylesheet in the collection's media folder that each note type @imports (see
# colorize.py). Anki syncs it with the media, so changing a group's colour recolours every note on every device.

def sync_stylesheet(groups=None):
    """Make the collection's stylesheet match the groups. True if the file changed. Does nothing while no
    collection is open."""
    if mw is None or mw.col is None:
        return False
    css = colorize.build_css(get_groups() if groups is None else groups)
    path = os.path.join(mw.col.media.dir(), colorize.CSS_FILENAME)
    try:
        with open(path, encoding="utf-8") as file:
            if file.read() == css:
                return False  # leave an unchanged file alone, or media sync would re-upload it
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8") as file:
        file.write(css)
    return True


def ensure_stylesheet_import(col, notetype_ids):
    """Add the @import of the stylesheet to these note types' CSS where it is missing; returns how many were
    changed. Only the styling changes, so Anki does not ask for a full sync."""
    changed = 0
    for notetype_id in set(notetype_ids):
        notetype = col.models.get(notetype_id)
        if notetype is None or colorize.has_import(notetype.get("css", "")):
            continue
        notetype["css"] = colorize.add_import(notetype.get("css", ""))
        col.models.update_dict(notetype)
        changed += 1
    return changed


# --- Colouring many notes at once --------------------------------------------------------------------------------

def run_bulk(parent, note_ids, remove, what):
    """Colour the words in `note_ids` (or, with remove=True, take the colouring out), as one undoable step."""
    note_ids = list(note_ids)
    if not note_ids:
        tooltip("There are no notes to change.", parent=parent)
        return
    action = "Remove the colouring from" if remove else "Color the words in"
    if not askUser(f"{action} {len(note_ids):,} notes in {what}?\n\n"
                   "Only notes that change are edited, and Edit → Undo reverts the whole run.",
                   parent=parent, title="🎨 Color Coding"):
        return
    config = read_config()
    outcome = {"changed": 0}

    def operation(col):
        matcher = colorize.make_matcher(config)
        convert = colorize.strip_html if remove else (lambda text: colorize.colorize_html(text, matcher))
        changed, with_spans = [], set()
        for note_id in note_ids:
            note = col.get_note(note_id)
            fields = [convert(field) for field in note.fields]
            if not remove and any(f'class="{colorize.SPAN_CLASS}"' in field for field in fields):
                with_spans.add(note.mid)
            if fields != note.fields:
                note.fields = fields
                changed.append(note)
        outcome["changed"] = len(changed)
        needs_import = [mid for mid in with_spans if not colorize.has_import(col.models.get(mid).get("css", ""))]
        if not changed and not needs_import:
            return OpChanges()
        step = col.add_custom_undo_entry("Color Coding")
        ensure_stylesheet_import(col, needs_import)
        if changed:
            col.update_notes(changed)
        return col.merge_undo_entries(step)  # the note type edit and the note updates become one undo step

    def done(_changes):
        sync_stylesheet()
        tooltip(f"{'Uncolored' if remove else 'Colored'} {outcome['changed']:,} of {len(note_ids):,} notes.",
                parent=parent)

    CollectionOp(parent, operation).success(done).run_in_background()


def bulk_for_deck(deck_id, remove):
    col = mw.col
    name = col.decks.name(deck_id)
    note_ids = col.find_notes(col.build_search_string(SearchNode(deck=name)))
    run_bulk(mw, note_ids, remove, f"the deck “{name}” and its subdecks")


def on_deck_options_menu(menu, deck_id):
    menu.addSeparator()
    for text, remove in (("🎨 Color Coding: color this deck's notes", False),
                         ("🎨 Color Coding: remove colors from this deck's notes", True)):
        action = menu.addAction(text)
        qconnect(action.triggered, lambda _checked=False, d=deck_id, r=remove: bulk_for_deck(d, r))


def on_browser_menus(browser):
    menu = browser.form.menu_Notes
    menu.addSeparator()
    for text, remove in (("🎨 Color Coding: color the words in selected notes", False),
                         ("🎨 Color Coding: remove colors from selected notes", True)):
        action = menu.addAction(text)
        qconnect(action.triggered,
                 lambda _checked=False, b=browser, r=remove: run_bulk(b, b.selected_notes(), r, "the selection"))


def _on_profile_open():
    try:
        sync_stylesheet()
    except Exception as error:
        print("Color Coding Groups: could not write the stylesheet:", error)

class ManualEditing(QMainWindow):
    data_saved = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Manual Editing of Data")
        self.layout = QVBoxLayout()
        self.text =QTextEdit()
        self.text.setText(json.dumps(read_config(), indent=2))

        self.saveButton = QPushButton("Save")
        self.saveButton.clicked.connect(self.save_btn_clicked)

        self.cancelButton = QPushButton("Cancel")
        self.cancelButton.clicked.connect(self.cancel_btn_clicked)

        self.btns = QWidget()
        self.btn_layout = QHBoxLayout()
        self.btn_layout.addWidget(self.cancelButton)
        self.btn_layout.addWidget(self.saveButton)
        self.btns.setLayout(self.btn_layout)

        self.layout.addWidget(self.text)
        self.layout.addWidget(self.btns)
        self.mayor_widget = QWidget()
        self.mayor_widget.setLayout(self.layout)

        self.setCentralWidget(self.mayor_widget)

    def save_btn_clicked(self):
        plain_text = self.text.toPlainText()
        try:
            write_config(json.loads(plain_text))
            self.data_saved.emit()
            self.close()
        except Exception as e:
            error_json = '{"groups": {"VEGF-Inhibitor": "MediumTurquoise", "TNF-Inhibitor": "DarkTurquoise"}, "entries": [{"word": "Ramucirumab", "group": "VEGF-Inhibitor"}, {"word": "Certolizumab", "group": "TNF-Inhibitor"}]}'
            QMessageBox.critical(self, "JSON Format Error", "Invalid JSON format. Please ensure the data is correctly formatted as a JSON object. Example format:\n" + error_json + "\nError details: " + str(e))
        

    def cancel_btn_clicked(self):
        self.close()


NEW_GROUP_ITEM = "➕ Create new group…"

# Sentinels used as the picker's result for its two action rows. The leading
# null byte keeps them from ever colliding with a real group name.
PICKER_NEW = "\x00__new_group__"
PICKER_MANAGE = "\x00__manage_groups__"


class EntryDialog(QDialog):
    """Add/edit a single word. Colour is not chosen here — it comes from the
    word's group. `groups` is a {name: color} dict; the dialog works on a copy
    and may create new groups, which the caller can read back via `.groups`.
    """

    def __init__(self, word='', group='', groups=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Entry')
        self.groups = dict(groups) if groups else {}
        self._loading = False
        self._prev_index = 0

        layout = QVBoxLayout()

        # Word / phrase field
        self.word_edit = QLineEdit(word)
        layout.addWidget(QLabel('Word or phrase:'))
        layout.addWidget(self.word_edit)

        # Group selector
        layout.addWidget(QLabel('Group:'))
        self.group_combo = QComboBox()
        self._reload_groups(select=group)
        self.group_combo.currentIndexChanged.connect(self.on_group_changed)
        layout.addWidget(self.group_combo)

        # Read-only preview of the group's colour
        self.color_preview = QLabel()
        self.color_preview.setFixedHeight(22)
        layout.addWidget(self.color_preview)
        self._update_preview()

        # Buttons for save or cancel
        buttons_layout = QHBoxLayout()
        self.btn_save = QPushButton('Save')
        self.btn_save.clicked.connect(self.accept)
        self.btn_cancel = QPushButton('Cancel')
        self.btn_cancel.clicked.connect(self.reject)
        buttons_layout.addWidget(self.btn_save)
        buttons_layout.addWidget(self.btn_cancel)
        layout.addLayout(buttons_layout)

        self.setLayout(layout)

    def _reload_groups(self, select=''):
        self._loading = True
        self.group_combo.clear()
        self.group_combo.addItem('(no group)', '')
        for name in sorted(self.groups, key=str.lower):
            self.group_combo.addItem(_color_icon(group_color(self.groups, name)), name, name)
        self.group_combo.addItem(NEW_GROUP_ITEM, None)
        idx = self.group_combo.findData(select or '')
        self.group_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._prev_index = self.group_combo.currentIndex()
        self._loading = False

    def on_group_changed(self, index):
        if self._loading:
            return
        if self.group_combo.itemData(index) is None:  # the sentinel item
            self._create_group()
        else:
            self._prev_index = index
            self._update_preview()

    def _create_group(self):
        dialog = GroupPropertiesDialog(parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, color, bold = dialog.get_data()
            if name:
                if name not in self.groups:
                    self.groups[name] = {"color": color, "bold": bold}
                self._reload_groups(select=name)
                self._update_preview()
                return
        # cancelled (or no name): revert the selection
        self._loading = True
        self.group_combo.setCurrentIndex(self._prev_index)
        self._loading = False

    def _update_preview(self):
        group = self.group_combo.currentData()
        color = group_color(self.groups, group) if group else ""
        if color:
            weight = "bold" if group_bold(self.groups, group) else "normal"
            self.color_preview.setStyleSheet(
                f"background-color: {color}; border: 1px solid #888; font-weight: {weight};")
            bold_txt = ", bold" if group_bold(self.groups, group) else ""
            self.color_preview.setText(f"  {group} — {color}{bold_txt}")
        else:
            self.color_preview.setStyleSheet("")
            self.color_preview.setText("  (ungrouped — no color)")

    def get_data(self):
        group = self.group_combo.currentData()
        return self.word_edit.text().strip(), (group or '')


class GroupPropertiesDialog(QDialog):
    """Create or edit a group: name, colour, and whether it renders bold.
    Returns (name, color, bold) via get_data().

    `words` (the words now in the group) is passed only when editing one: they are listed, read-only, under the
    properties. A new group has none yet, so creating one shows no list."""

    def __init__(self, name='', color='#ffffff', bold=False, parent=None, words=None):
        super().__init__(parent)
        self.setWindowTitle('Group')
        self.color = QColor(color) if color else QColor('white')

        layout = QVBoxLayout()

        layout.addWidget(QLabel('Group name:'))
        self.name_edit = QLineEdit(name)
        layout.addWidget(self.name_edit)

        layout.addWidget(QLabel('Color:'))
        self.color_btn = QPushButton('Choose color')
        self.color_btn.clicked.connect(self.choose_color)
        layout.addWidget(self.color_btn)
        self._update_color_btn()

        self.bold_check = QCheckBox('Bold')
        self.bold_check.setChecked(bool(bold))
        layout.addWidget(self.bold_check)

        self.words_list = None
        if words is not None:
            layout.addWidget(QLabel(f'Words in this group ({len(words)}):'))
            self.words_list = QListWidget()
            self.words_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            self.words_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.words_list.addItems(words)
            if not words:
                placeholder = QListWidgetItem("(no words yet: add them from the editor or in the Words tab)")
                placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
                self.words_list.addItem(placeholder)
            layout.addWidget(self.words_list, 1)  # the list takes the room the dialog gains when it is enlarged
            self.resize(360, 460)

        buttons = QHBoxLayout()
        self.btn_ok = QPushButton('OK')
        self.btn_ok.clicked.connect(self.accept)
        self.btn_cancel = QPushButton('Cancel')
        self.btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(self.btn_ok)
        buttons.addWidget(self.btn_cancel)
        layout.addLayout(buttons)

        self.setLayout(layout)

    def choose_color(self):
        color = QColorDialog.getColor(self.color, self, 'Choose group color')
        if color.isValid():
            self.color = color
            self._update_color_btn()

    def _update_color_btn(self):
        self.color_btn.setStyleSheet(f'background-color: {self.color.name()}')

    def get_data(self):
        return self.name_edit.text().strip(), self.color.name(), self.bold_check.isChecked()


class GroupPickerDialog(QDialog):
    """Keyboard-first group chooser shown after the shortcut.

    Focus starts in the filter box: type to narrow the list, ↑/↓ (or PageUp/
    PageDown) to move, Enter to pick, Esc to cancel — no mouse needed. Two action
    rows are always offered at the bottom: create a new group (pre-named with the
    filter text) or open the group manager. Results are read back via
    get_result(): a group name, or one of PICKER_NEW / PICKER_MANAGE.
    """

    def __init__(self, word, groups, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set color group")
        self.resize(320, 380)
        self.groups = dict(groups)
        self._result = None

        layout = QVBoxLayout()
        layout.addWidget(QLabel(f'Color “{word}” as:'))

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Type to filter or name a new group…")
        self.filter_edit.textChanged.connect(self._refresh)
        self.filter_edit.installEventFilter(self)
        layout.addWidget(self.filter_edit)

        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _it: self._accept_current())
        layout.addWidget(self.list)

        self.setLayout(layout)
        self._refresh()
        self.filter_edit.setFocus()

    def filter_text(self):
        return self.filter_edit.text().strip()

    def _refresh(self):
        needle = self.filter_edit.text().strip().lower()
        self.list.clear()
        for name in sorted(self.groups, key=str.lower):
            if needle and needle not in name.lower():
                continue
            item = QListWidgetItem(_color_icon(group_color(self.groups, name)), name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(item)

        typed = self.filter_text()
        new_label = f'➕ Create new group “{typed}”…' if typed else "➕ Create new group…"
        new_item = QListWidgetItem(new_label)
        new_item.setData(Qt.ItemDataRole.UserRole, PICKER_NEW)
        self.list.addItem(new_item)

        manage_item = QListWidgetItem("⚙ Manage groups…")
        manage_item.setData(Qt.ItemDataRole.UserRole, PICKER_MANAGE)
        self.list.addItem(manage_item)

        self.list.setCurrentRow(0)

    def _accept_current(self):
        item = self.list.currentItem()
        if item is None:
            return
        self._result = item.data(Qt.ItemDataRole.UserRole)
        self.accept()

    def get_result(self):
        return self._result

    def eventFilter(self, obj, event):
        # Keep typing focus in the filter box while ↑/↓ drive the list and Enter
        # accepts, so the whole dialog is operable without leaving the keyboard.
        if obj is self.filter_edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            count = self.list.count()
            if count and key in (Qt.Key.Key_Down, Qt.Key.Key_Up,
                                 Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
                row = self.list.currentRow()
                if key == Qt.Key.Key_Down:
                    row = min(row + 1, count - 1)
                elif key == Qt.Key.Key_Up:
                    row = max(row - 1, 0)
                elif key == Qt.Key.Key_PageDown:
                    row = min(row + 5, count - 1)
                else:
                    row = max(row - 5, 0)
                self.list.setCurrentRow(row)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._accept_current()
                return True
        return super().eventFilter(obj, event)


class ShareDialog(QDialog):
    def __init__(self, data, parent=None):
        super().__init__(parent)
        self.data = data
        self.setWindowTitle("Export Your Dataset")
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout()

        # Message Label
        message_label = QLabel("""
        <p><strong>Export your groups and words as a JSON file.</strong><br>
        Use it as a backup, copy it to another computer, or share it with others.</p>
        <p>To share it publicly, open an issue or pull request at
        <a href="https://github.com/pointtonull/anki-colorcoding-groups">github.com/pointtonull/anki-colorcoding-groups</a>.</p>
        <p>Please choose a location to save your dataset file below:</p>
        """)
        message_label.setOpenExternalLinks(True)
        message_label.setTextFormat(Qt.TextFormat.RichText)  


        layout.addWidget(message_label)

        # Save Button
        save_button = QPushButton("Save Dataset As...")
        save_button.clicked.connect(self.save_file)
        layout.addWidget(save_button)

        self.setLayout(layout)

    def save_file(self):
        options = QFileDialog.Option.DontUseNativeDialog
        file_name, _ = QFileDialog.getSaveFileName(self, 
                                                "Save File", 
                                                "", 
                                                "JSON Files (*.json)", 
                                                options=options)
        if file_name:
            with open(file_name, 'w') as f:
                json.dump(self.data, f, indent=4)
            self.accept()

class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Settings')
        self.resize(420, 460)

        settings = self.read_settings()

        layout = QVBoxLayout()

        # Bold is configured per group now (see the Groups tab).
        self.autoColorCheckBox = QCheckBox("Automatically color all fields when a note opens in the editor")
        self.autoColorCheckBox.setChecked(settings.get('autoColorAllFields', False))
        layout.addWidget(self.autoColorCheckBox)

        layout.addWidget(QLabel("…only for notes in the highlighted decks (and their subdecks).\n"
                                "Click a deck to highlight or clear it; none highlighted = every deck."))
        self.deckList = QListWidget()
        self.deckList.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        chosen = {name.lower() for name in settings.get('autoColorDecks', [])}
        for name in sorted((deck.name for deck in mw.col.decks.all_names_and_ids(include_filtered=False)),
                           key=str.lower):
            item = QListWidgetItem(name)
            self.deckList.addItem(item)
            item.setSelected(name.lower() in chosen)
        self.deckList.setEnabled(self.autoColorCheckBox.isChecked())
        self.autoColorCheckBox.toggled.connect(self.deckList.setEnabled)
        layout.addWidget(self.deckList)

        buttons = QHBoxLayout()
        self.btnSave = QPushButton("Save")
        self.btnSave.clicked.connect(self.save_settings)
        self.btnCancel = QPushButton("Cancel")
        self.btnCancel.clicked.connect(self.cancel_settings)
        buttons.addWidget(self.btnSave)
        buttons.addWidget(self.btnCancel)
        layout.addLayout(buttons)

        self.setLayout(layout)

    def cancel_settings(self):
        print("Changes canceled!")
        self.close()

    def chosen_decks(self):
        return [item.text() for item in self.deckList.selectedItems()]

    def save_settings(self):
        settings = self.read_settings()  # keep any other keys
        settings['autoColorAllFields'] = self.autoColorCheckBox.isChecked()
        settings['autoColorDecks'] = self.chosen_decks()
        self.write_settings(settings)
        self.accept()

    @staticmethod
    def write_settings(settings):
        write_settings(settings)

    @staticmethod
    def read_settings():
        return read_settings()


SUGGESTIONS_KEY = "colorSuggestions"  # in settings.json: {"provider", "baseUrl", "model", "apiKey"}
SKIP_ASK_KEY = "sendWithoutAsking"  # in settings.json: [host, ...] the user chose not to be asked about again


def suggestion_lightness():
    """OKLCH lightness for suggested colours: bright on a dark theme, darker on a light one (same contrast)."""
    try:
        from aqt.theme import theme_manager
        return palette.LIGHTNESS_DARK if theme_manager.night_mode else palette.LIGHTNESS_LIGHT
    except Exception:
        return palette.LIGHTNESS_DARK


def embedding_cache():
    """The embeddings already received (user_files/embedding_cache.db), so that running Suggest Colors or Reorganize
    again only asks the service about new or changed texts. The file holds the user's words: it is git-ignored and
    never packaged, like settings.json."""
    return embeddings.EmbeddingCache(os.path.join(addon_folder, "user_files", embeddings.CACHE_FILE))


def compute_color_suggestions(texts, provider, lightness, refresh=False):
    """[(group name, '#rrggbb')] in colour-wheel order. Network and maths, no Qt: it runs in a background thread.
    `texts` is [(name, text sent)] from embeddings.group_texts; those the cache holds are not sent (all of them are
    with `refresh`)."""
    vectors = embeddings.request_embeddings_cached([text for _, text in texts], provider["baseUrl"], provider["model"],
                                                   provider["apiKey"], cache=embedding_cache(), refresh=refresh)
    order, colours = palette.suggest_palette(vectors, lightness)
    return [(texts[i][0], colours[i]) for i in order]


def _report_progress(done, total):
    """Show how far the embedding requests are, from the background thread. Never lets a display glitch stop them."""
    try:
        mw.taskman.run_on_main(lambda: mw.progress.update(label=f"Embedding the words… {done} of {total}",
                                                          value=done, max=total))
    except Exception:
        pass


def compute_reorganization(entries, labels, provider, refresh=False):
    """Every recommendation (at the most lenient level; the dialog filters) for `entries`, whose groups are `labels`
    ("" for none). Network and maths, no Qt: it runs in a background thread. Only the words are sent, and only those
    the cache does not hold (all of them with `refresh`)."""
    texts, index = embeddings.entry_texts(entries)
    vectors = embeddings.request_embeddings_cached(texts, provider["baseUrl"], provider["model"], provider["apiKey"],
                                                   cache=embedding_cache(), refresh=refresh,
                                                   timeout=embeddings.WORD_TIMEOUT_S,
                                                   batch_size=embeddings.WORD_BATCH_SIZE, progress=_report_progress)
    return regroup.analyse(labels, [vectors[i] if i is not None else None for i in index], regroup.LENIENT)


def _check_cell(table, row):
    """A centred checkbox in column 0 of `row` (ticked); returns it."""
    check = QCheckBox()
    check.setChecked(True)
    holder = QWidget()
    holder_layout = QHBoxLayout(holder)
    holder_layout.setContentsMargins(8, 0, 8, 0)
    holder_layout.addWidget(check)
    table.setCellWidget(row, 0, holder)
    return check


def _swatch_item(color):
    item = QTableWidgetItem(color or "–")
    if color:
        background = QColor(color)
        item.setBackground(background)
        item.setForeground(QColor("#000000") if background.lightness() > 140 else QColor("#ffffff"))
    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
    return item


def askToSend(text, parent, title, host):
    """Ask before text leaves this computer for `host`. Returns (agreed, never_ask_again). The box only counts with a
    Yes, so declining never switches the question off."""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(text)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    box.setDefaultButton(QMessageBox.StandardButton.Yes)
    never_again = QCheckBox(f"Don't ask again for {host}")
    box.setCheckBox(never_again)
    box.exec()
    clicked = box.clickedButton()
    agreed = clicked is not None and box.standardButton(clicked) == QMessageBox.StandardButton.Yes
    return agreed, agreed and never_again.isChecked()


class _EmbeddingServiceMixin:
    """The embedding-service form shared by the dialogs that ask one (Suggest Colors, Reorganize): which service, its
    address, model and key, what each request would send (`_sends_text`, the dialog's own) and the checks before a
    request. The service is remembered in settings.json under SUGGESTIONS_KEY, so both dialogs share one setup.

    A dialog calls `_add_service_form(layout)` while building its layout, then needs `statusLabel` (a QLabel) and
    `_set_busy(bool)`, and must stop reacting once `_closed` is set."""

    def _add_service_form(self, layout):
        self._closed = False
        self._edits = {}  # what was typed for each service, so switching back and forth loses nothing
        stored = embeddings.normalize_provider_settings(read_settings().get(SUGGESTIONS_KEY))
        self._current = stored["provider"]
        skipped = read_settings().get(SKIP_ASK_KEY)
        self._skip_hosts = {host for host in skipped if isinstance(host, str)} if isinstance(skipped, list) else set()

        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)  # room for a whole URL
        self.providerCombo = QComboBox()
        for key, preset in embeddings.PROVIDERS.items():
            self.providerCombo.addItem(preset["label"], key)
        self.providerCombo.setCurrentIndex(self.providerCombo.findData(self._current))
        self.addressEdit = QLineEdit()
        self.modelEdit = QLineEdit()
        self.keyEdit = QLineEdit()
        self.keyEdit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Service:", self.providerCombo)
        form.addRow("Address:", self.addressEdit)
        form.addRow("Model:", self.modelEdit)
        form.addRow("API key:", self.keyEdit)
        layout.addLayout(form)
        self._load_fields(stored)
        self.providerCombo.currentIndexChanged.connect(self._switch_provider)
        self.addressEdit.textChanged.connect(self._update_privacy)

        self.refreshCheck = QCheckBox("Ask the service again for everything (ignore the embeddings saved earlier)")
        self.refreshCheck.setToolTip(
            "What a service and model already embedded is kept on this computer (user_files/embedding_cache.db), so "
            "pressing the button again only asks about new or changed texts. Tick this after the model behind a name "
            "was updated. It applies to the next run only.")
        layout.addWidget(self.refreshCheck)

        self.privacyLabel = QLabel()
        self.privacyLabel.setWordWrap(True)
        layout.addWidget(self.privacyLabel)

        self.askCheck = QCheckBox()  # the way back from "Don't ask again"; text and state follow the address
        self.askCheck.setToolTip(
            "Untick to stop being asked before text is sent to this address (the confirmation's \"Don't ask again\" "
            "does the same). Remembered per address in user_files/settings.json once you press the dialog's button.")
        self.askCheck.toggled.connect(self._ask_toggled)
        layout.addWidget(self.askCheck)
        self._update_privacy()

    def _sends_text(self, host):
        """The sentence telling what pressing the button sends to `host` (a remote one)."""
        raise NotImplementedError

    def _set_busy(self, busy):
        raise NotImplementedError

    def _fields(self):
        return {"baseUrl": self.addressEdit.text().strip(), "model": self.modelEdit.text().strip(),
                "apiKey": self.keyEdit.text().strip()}

    def _load_fields(self, settings):
        self.addressEdit.setText(settings["baseUrl"])
        self.modelEdit.setText(settings["model"])
        self.keyEdit.setText(settings["apiKey"])
        self.keyEdit.setPlaceholderText({"openai": "sk-… (or set OPENAI_API_KEY)",
                                         "ollama": "not needed"}.get(self._current, "only if the service needs one"))

    def _switch_provider(self, index):
        self._edits[self._current] = self._fields()
        self._current = self.providerCombo.itemData(index)
        typed = self._edits.get(self._current, {})  # empty fields fall back to the new service's preset
        self._load_fields(embeddings.normalize_provider_settings({"provider": self._current, **typed}))
        self._update_privacy()

    def provider_settings(self):
        """What a request uses: the fields as typed, an empty OpenAI key read from OPENAI_API_KEY."""
        return embeddings.normalize_provider_settings({"provider": self._current, **self._fields()}, os.environ)

    def _update_privacy(self, *_):
        address = self.addressEdit.text()
        host = embeddings.host_of(address)
        if not host:
            text = "Enter the address of an OpenAI-compatible service."
        elif embeddings.sends_off_this_computer(address):
            text = self._sends_text(host)
        else:
            text = f"Everything stays on this computer ({host})."
        self.privacyLabel.setText(text)
        self._update_ask_check()

    def _update_ask_check(self):
        """Show, for a service off this computer, whether it asks before sending (ticked) or has been told not to."""
        address = self.addressEdit.text()
        host = embeddings.host_of(address)
        self.askCheck.setVisible(bool(host) and embeddings.sends_off_this_computer(address))
        self.askCheck.setText(f"Ask before sending to {host}")
        self.askCheck.blockSignals(True)  # showing the stored choice is not the user changing it
        self.askCheck.setChecked(host not in self._skip_hosts)
        self.askCheck.blockSignals(False)

    def _ask_toggled(self, asking):
        host = embeddings.host_of(self.addressEdit.text())
        if host:
            (self._skip_hosts.discard if asking else self._skip_hosts.add)(host)
            self._save_skip_hosts()

    def _save_skip_hosts(self):
        """Write the hosts not asked about at once, whatever else the form holds: turning the question back on must
        stick even if the dialog is closed without a run (the rest of the form is saved only by a run)."""
        settings = read_settings()
        if self._skip_hosts:
            settings[SKIP_ASK_KEY] = sorted(self._skip_hosts)
        else:
            settings.pop(SKIP_ASK_KEY, None)
        write_settings(settings)

    def _confirmed_to_send(self, text, title, address):
        """Whether the user agrees to send what `text` lists to the service at `address` (one off this computer):
        yes without asking for a host they chose not to be asked about, otherwise through the confirmation, whose
        "Don't ask again" is saved at once by `_save_skip_hosts`."""
        host = embeddings.host_of(address)
        if host in self._skip_hosts:
            return True
        agreed, never_again = askToSend(text, self, title, host)
        if never_again:
            self._skip_hosts.add(host)
            self._save_skip_hosts()
            self._update_ask_check()
        return agreed

    def _status(self, text, error=False):
        self.statusLabel.setStyleSheet("color: #d9534f;" if error else "")
        self.statusLabel.setText(text)

    def _texts_to_send(self, texts, provider):
        """The distinct `texts` the request would really send: not the ones this service and model already embedded
        (see embedding_cache), unless "ask again for everything" is ticked."""
        return embeddings.uncached_texts(texts, provider["baseUrl"], provider["model"], embedding_cache(),
                                         self.refreshCheck.isChecked())

    def _asking_status(self, total, to_send, what):
        """The status while the request runs: says how much of the work is already saved on this computer."""
        if not to_send:
            return "Using the embeddings saved earlier; nothing is sent…"
        if len(to_send) < total:
            return (f"Asking the embedding service for {len(to_send)} of {total} {what} "
                    f"(the others were embedded before)…")
        return "Asking the embedding service…"

    @staticmethod
    def _saved_note(total, to_send):
        """A sentence for the confirmation: how many are not sent because they were embedded before ('' if none)."""
        return f"\n\n({total - len(to_send)} more were embedded before and are not sent again.)" if len(to_send) < total else ""

    def _save_service(self):
        settings = read_settings()
        settings[SUGGESTIONS_KEY] = {"provider": self._current, **self._fields()}  # the typed key, never the env one
        write_settings(settings)

    def _checked_provider(self):
        """The provider settings once the address and model are usable; otherwise says what is wrong and gives None."""
        provider = self.provider_settings()
        try:
            embeddings.endpoint_url(provider["baseUrl"])
        except embeddings.EmbeddingError as error:
            self._status(str(error), error=True)
            return None
        if not provider["model"]:
            self._status("Enter the name of an embedding model.", error=True)
            return None
        return provider

    def _on_failed(self, error):
        if self._closed:
            return
        self._set_busy(False)
        if isinstance(error, embeddings.EmbeddingError):
            self._status(str(error), error=True)
        else:  # a bug, not the user's doing: keep the details in the console
            traceback.print_exception(type(error), error, error.__traceback__)
            self._status(f"Unexpected error: {error!r}", error=True)

    def done(self, result):
        self._closed = True
        super().done(result)


class SuggestColorsDialog(_EmbeddingServiceMixin, QDialog):
    """Suggest a colour for every group so that groups with a similar meaning get similar colours (see palette.py).

    The meaning is measured by an embedding model from each group's name and a few of its words, asked of an
    OpenAI-compatible service (OpenAI, Ollama, ...) only when "Suggest" is pressed. The dialog works on the groups it
    is given and changes nothing itself: `get_colors()` returns {group: '#rrggbb'} for the rows left ticked."""

    def __init__(self, groups, entries, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Suggest Colors")
        self.resize(540, 600)
        self.groups = groups
        self.texts = embeddings.group_texts(groups, entries)
        self.suggested = []  # [(group, '#rrggbb')] in colour-wheel order
        self.checks = {}

        layout = QVBoxLayout()
        intro = QLabel("Groups with a similar meaning get similar colours. An embedding model measures the meaning "
                       "from each group's name and a few of its words, which are sent to the service below only "
                       "when you press Suggest.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self._add_service_form(layout)

        self.btnSuggest = QPushButton("Suggest")
        self.btnSuggest.clicked.connect(self.suggest)
        layout.addWidget(self.btnSuggest)

        self.statusLabel = QLabel("")
        self.statusLabel.setWordWrap(True)
        layout.addWidget(self.statusLabel)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Use", "Group", "Now", "Suggested"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.btnApply = QPushButton("Apply")
        self.btnApply.setEnabled(False)
        self.btnApply.clicked.connect(self.accept)
        self.btnCancel = QPushButton("Cancel")
        self.btnCancel.clicked.connect(self.reject)
        buttons.addWidget(self.btnApply)
        buttons.addWidget(self.btnCancel)
        layout.addLayout(buttons)

        self.setLayout(layout)

    def _sends_text(self, host):
        return (f"Pressing Suggest sends up to {len(self.texts)} group names and up to {embeddings.MAX_WORDS_PER_GROUP} "
                f"of their words each to {host} (not the ones it embedded before).")

    def _set_busy(self, busy):
        self.btnSuggest.setEnabled(not busy)

    # --- asking --------------------------------------------------------------------------------------------------

    def suggest(self):
        if len(self.texts) < 2:
            self._status("Add at least two groups first.", error=True)
            return
        provider = self._checked_provider()
        if provider is None:
            return
        to_send = self._texts_to_send([text for _, text in self.texts], provider)
        if to_send and embeddings.sends_off_this_computer(provider["baseUrl"]):
            preview = "\n".join(to_send[:6]) + ("\n…" if len(to_send) > 6 else "")
            if not self._confirmed_to_send(
                    f"Send these {len(to_send)} group descriptions to {embeddings.host_of(provider['baseUrl'])}?"
                    f"\n\n{preview}{self._saved_note(len(self.texts), to_send)}", "Suggest Colors", provider["baseUrl"]):
                return
        self._save_service()
        self._set_busy(True)
        self._status(self._asking_status(len(self.texts), to_send, "group descriptions"))
        texts, lightness, refresh = self.texts, suggestion_lightness(), self.refreshCheck.isChecked()
        QueryOp(parent=self, op=lambda _col: compute_color_suggestions(texts, provider, lightness, refresh),
                success=self._on_suggested).failure(self._on_failed).with_progress(
            "Asking the embedding service…").run_in_background()

    def _on_suggested(self, suggested):
        if self._closed:
            return
        self._set_busy(False)
        self.refreshCheck.setChecked(False)  # asking again for everything is for one run
        self.suggested = suggested
        self.checks = {}
        self.table.setRowCount(len(suggested))
        for row, (name, color) in enumerate(suggested):
            self.checks[name] = _check_cell(self.table, row)
            self.table.setItem(row, 1, QTableWidgetItem(name))
            self.table.setItem(row, 2, _swatch_item(group_color(self.groups, name)))
            self.table.setItem(row, 3, _swatch_item(color))
        self.btnApply.setEnabled(True)
        self._status(f"Colours for {len(suggested)} groups, in colour-wheel order: neighbours mean similar things. "
                     "Untick a group to keep its current colour.")

    def get_colors(self):
        return {name: color for name, color in self.suggested if self.checks[name].isChecked()}


SENSITIVITIES = (("Clear cases only", 0), ("Likely (recommended)", 1), ("Include borderline", 2))  # (label, level)
DEFAULT_SENSITIVITY = 1


class ReorganizeGroupsDialog(_EmbeddingServiceMixin, QDialog):
    """Recommend how to tidy the groups: words that sit better in another group, words with no group yet, groups
    that could be joined, groups that hold two things (see regroup.py).

    Every word is embedded (only the words are sent, and only when "Analyse" is pressed) and judged against the
    user's own groups. The dialog changes nothing itself: `get_result()` returns (groups, entries, applied) for the
    rows left ticked, as `regroup.apply` makes them, for the caller to keep or drop."""

    def __init__(self, groups, entries, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reorganize Groups")
        self.resize(980, 660)
        self.groups = groups
        self.entries = entries
        self.texts, _ = embeddings.entry_texts(entries)
        self.labels = [entry.get("group") if entry.get("group") in groups else "" for entry in entries]
        self.words = [" ".join(str(entry.get("word") or "").split())[:embeddings.MAX_WORD_CHARS] for entry in entries]
        self.recommendations = []  # all of them, at the most lenient level
        self.analysed = False
        self._rows = []  # what the table shows: [(recommendation, QCheckBox, QLineEdit or None)]
        self._remembered = {}  # id(recommendation) -> (ticked, name), kept when the sensitivity changes

        layout = QVBoxLayout()
        intro = QLabel("Finds words that sit better in another group, words with no group yet, groups that could be "
                       "joined and groups that mix two things. The words are compared by meaning with an embedding "
                       "model; nothing changes until you tick what you agree with and press Apply.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self._add_service_form(layout)

        row = QHBoxLayout()
        self.btnAnalyse = QPushButton("Analyse")
        self.btnAnalyse.clicked.connect(self.analyse)
        row.addWidget(self.btnAnalyse, 1)
        row.addWidget(QLabel("Show:"))
        self.sensitivityCombo = QComboBox()
        for label, level in SENSITIVITIES:
            self.sensitivityCombo.addItem(label, level)
        self.sensitivityCombo.setCurrentIndex(self.sensitivityCombo.findData(DEFAULT_SENSITIVITY))
        self.sensitivityCombo.currentIndexChanged.connect(self._fill)
        row.addWidget(self.sensitivityCombo)
        layout.addLayout(row)

        self.statusLabel = QLabel("")
        self.statusLabel.setWordWrap(True)
        layout.addWidget(self.statusLabel)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Use", "Suggestion", "Why", "Confidence", "New group name"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in (0, 3, 4):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.btnApply = QPushButton("Apply")
        self.btnApply.setEnabled(False)
        self.btnApply.clicked.connect(self.accept)
        self.btnCancel = QPushButton("Cancel")
        self.btnCancel.clicked.connect(self.reject)
        buttons.addWidget(self.btnApply)
        buttons.addWidget(self.btnCancel)
        layout.addLayout(buttons)

        self.setLayout(layout)

    def _sends_text(self, host):
        return (f"Pressing Analyse sends up to {len(self.texts)} distinct words to {host} (not the ones it embedded "
                f"before): only the words, no group names and no notes.")

    def _set_busy(self, busy):
        self.btnAnalyse.setEnabled(not busy)

    # --- asking --------------------------------------------------------------------------------------------------

    def analyse(self):
        if len(self.groups) < 2 or len(self.texts) < 4:
            self._status("Add at least two groups and a few words first.", error=True)
            return
        provider = self._checked_provider()
        if provider is None:
            return
        to_send = self._texts_to_send(self.texts, provider)
        if to_send and embeddings.sends_off_this_computer(provider["baseUrl"]):
            preview = ", ".join(to_send[:8]) + (", …" if len(to_send) > 8 else "")
            if not self._confirmed_to_send(
                    f"Send these {len(to_send)} words to {embeddings.host_of(provider['baseUrl'])}?\n\n"
                    f"Only the words are sent: no group names, no notes.\n\n{preview}"
                    f"{self._saved_note(len(self.texts), to_send)}", "Reorganize Groups", provider["baseUrl"]):
                return
        self._save_service()
        self._set_busy(True)
        self._status(self._asking_status(len(self.texts), to_send, "words"))
        entries, labels, refresh = self.entries, self.labels, self.refreshCheck.isChecked()
        QueryOp(parent=self, op=lambda _col: compute_reorganization(entries, labels, provider, refresh),
                success=self._on_analysed).failure(self._on_failed).with_progress(
            "Embedding the words…").run_in_background()

    def _on_analysed(self, recommendations):
        if self._closed:
            return
        self._set_busy(False)
        self.refreshCheck.setChecked(False)  # asking again for everything is for one run
        self.recommendations = recommendations
        self.analysed = True
        self._rows, self._remembered = [], {}  # a new analysis: nothing carries over from the last one
        self._fill()

    # --- showing them --------------------------------------------------------------------------------------------

    def _fill(self, *_):
        if not self.analysed:
            return
        for recommendation, check, edit in self._rows:  # keep what was ticked or typed across a change of filter
            self._remembered[id(recommendation)] = (check.isChecked(), edit.text() if edit else "")
        level = self.sensitivityCombo.currentData()
        shown = [r for r in self.recommendations if r.level <= level]
        self.table.clearContents()
        self.table.setRowCount(len(shown))
        self._rows = []
        for row, recommendation in enumerate(shown):
            ticked, name = self._remembered.get(id(recommendation), (True, recommendation.name))
            check = _check_cell(self.table, row)
            check.setChecked(ticked)
            check.toggled.connect(self._update_apply)
            what, why = regroup.describe(recommendation, self.words)
            self.table.setItem(row, 1, self._text_item(what))
            self.table.setItem(row, 2, self._text_item(why))
            self.table.setItem(row, 3, self._text_item(regroup.LEVELS[recommendation.level]))
            edit = None
            if recommendation.kind == "split":
                edit = QLineEdit(name)
                self.table.setCellWidget(row, 4, edit)
            self._rows.append((recommendation, check, edit))
        self.table.resizeRowsToContents()
        hidden = len(self.recommendations) - len(shown)
        if shown:
            self._status(f"{self._summary(shown)}. Untick what you disagree with; rename a new group if you like."
                         + (f" {hidden} more at a lower confidence." if hidden else ""))
        else:
            self._status("Nothing to suggest: your groups look consistent."
                         + (f" ({hidden} more at a lower confidence: change “Show”.)" if hidden else ""))
        self._update_apply()

    @staticmethod
    def _text_item(text):
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        return item

    @staticmethod
    def _summary(shown):
        counts = {}
        for recommendation in shown:
            counts[recommendation.kind] = counts.get(recommendation.kind, 0) + 1
        names = {"move": "word to move", "assign": "ungrouped word to place", "merge": "join", "split": "split"}
        return ", ".join(f"{counts[kind]} {names[kind]}{'' if counts[kind] == 1 else 's'}" for kind in names
                         if kind in counts)

    def _update_apply(self, *_):
        count = len(self.chosen())
        self.btnApply.setEnabled(count > 0)
        self.btnApply.setText(f"Apply {count} change{'' if count == 1 else 's'}" if count else "Apply")

    # --- the answer ----------------------------------------------------------------------------------------------

    def chosen(self):
        """The ticked recommendations, a split carrying the name typed for its new group."""
        return [replace(recommendation, name=edit.text()) if edit else recommendation
                for recommendation, check, edit in self._rows if check.isChecked()]

    def get_result(self):
        """(groups, entries, applied): copies after the ticked recommendations; `applied` counts them by kind."""
        return regroup.apply(self.groups, self.entries, self.chosen(), suggestion_lightness())


class GroupsView(QWidget):
    """The groups table and what can be done to a group: add, edit (name, colour, bold, and the words inside it),
    delete, Suggest Colors and Reorganize. Works on copies of `groups`/`entries` and emits `changed` after every
    edit. Whoever hosts it decides when an edit is kept: the settings window saves at once (like everything in it),
    the group manager dialog only when it is saved.

    Deleting a group leaves its words in place but ungrouped (uncolored until reassigned).
    """

    changed = pyqtSignal()

    def __init__(self, groups, entries, parent=None):
        super().__init__(parent)
        self.needs_recolor = False  # True once words changed group: notes already coloured keep the old group

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)  # the host's own margins are enough

        top = QHBoxLayout()
        self.btnAddGroup = QPushButton("Add Group")
        self.btnAddGroup.clicked.connect(self.add_group)
        top.addWidget(self.btnAddGroup)
        self.btnSuggest = QPushButton("Suggest Colors…")
        self.btnSuggest.setToolTip("Give groups with a similar meaning similar colours")
        self.btnSuggest.clicked.connect(self.suggest_colors)
        top.addWidget(self.btnSuggest)
        self.btnReorganize = QPushButton("Reorganize…")
        self.btnReorganize.setToolTip("Find words that fit another group better, groups to join and groups to split")
        self.btnReorganize.clicked.connect(self.reorganize)
        top.addWidget(self.btnReorganize)
        layout.addLayout(top)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Group", "Color", "Bold", "Edit", "Delete"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)

        self.setLayout(layout)
        self.set_data(groups, entries)

    def set_data(self, groups, entries):
        """Show these groups and words (copies are kept: edits here never touch the caller's)."""
        self.groups = dict(groups)
        self.entries = [dict(e) for e in entries]
        self.refresh()

    def snapshot(self):
        """Copies of the groups and words as they are now."""
        return dict(self.groups), [dict(e) for e in self.entries]

    def _edited(self):
        self.refresh()
        self.changed.emit()

    def refresh(self):
        self.table.clearContents()
        self.table.setRowCount(0)
        for name in sorted(self.groups, key=str.lower):
            color = group_color(self.groups, name)
            bold = group_bold(self.groups, name)
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))

            swatch = QTableWidgetItem(color)
            swatch.setBackground(QColor(color))
            self.table.setItem(row, 1, swatch)

            self.table.setItem(row, 2, QTableWidgetItem("Yes" if bold else "No"))

            btnEdit = QPushButton("Edit")
            btnEdit.clicked.connect(lambda _=False, n=name: self.edit_group(n))
            self.table.setCellWidget(row, 3, btnEdit)

            btnDelete = QPushButton("Delete")
            btnDelete.clicked.connect(lambda _=False, n=name: self.delete_group(n))
            self.table.setCellWidget(row, 4, btnDelete)

    def add_group(self):
        dialog = GroupPropertiesDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name, color, bold = dialog.get_data()
        if not name:
            return
        if name in self.groups:
            QMessageBox.warning(self, "Group exists", f"A group named “{name}” already exists.")
            return
        self.groups[name] = {"color": color, "bold": bold}
        self._edited()

    def words_in(self, name):
        """The words of group `name`, as written (the matching is smart-case: never lower-cased), in alphabetical order."""
        return sorted((e.get("word", "") for e in self.entries if e.get("group") == name), key=str.lower)

    def edit_group(self, name):
        dialog = GroupPropertiesDialog(name, group_color(self.groups, name),
                                       group_bold(self.groups, name), parent=self, words=self.words_in(name))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new_name, color, bold = dialog.get_data()
        if not new_name:
            return
        if new_name != name and new_name in self.groups:
            QMessageBox.warning(self, "Group exists", f"A group named “{new_name}” already exists.")
            return
        if new_name != name:  # rename: move the key and repoint its words
            self.groups.pop(name, None)
            for e in self.entries:
                if e.get("group") == name:
                    e["group"] = new_name
        self.groups[new_name] = {"color": color, "bold": bold}
        self._edited()

    def suggest_colors(self):
        if len(self.groups) < 2:
            QMessageBox.information(self, "Suggest Colors", "Add at least two groups first.")
            return
        dialog = SuggestColorsDialog(self.groups, self.entries, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        for name, color in dialog.get_colors().items():
            self.groups[name] = {"color": color, "bold": group_bold(self.groups, name)}
        self._edited()

    def reorganize(self):
        if len(self.groups) < 2:
            QMessageBox.information(self, "Reorganize Groups", "Add at least two groups first.")
            return
        dialog = ReorganizeGroupsDialog(self.groups, self.entries, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.groups, self.entries, applied = dialog.get_result()
        self.needs_recolor = self.needs_recolor or bool(applied)
        self._edited()

    def delete_group(self, name):
        count = sum(1 for e in self.entries if e.get("group") == name)
        msg = f"Delete group “{name}”?"
        if count:
            msg += f"\n\n{count} word(s) will stay but become ungrouped (uncolored)."
        if QMessageBox.question(self, "Delete group", msg) != QMessageBox.StandardButton.Yes:
            return
        self.groups.pop(name, None)
        for e in self.entries:
            if e.get("group") == name:
                e["group"] = ""
        self._edited()


class GroupManagerDialog(QDialog):
    """The groups view in a window of its own, with Save and Cancel: the picker's "Manage groups…" opens it. Nothing
    is kept unless the dialog is accepted; the caller reads the result back via `get_data()`. (The settings window
    shows the same view as its first tab and saves each edit at once instead.)"""

    def __init__(self, groups, entries, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Manage Groups")
        self.resize(420, 400)

        self.view = GroupsView(groups, entries, self)
        # the view's own widgets, reachable as they always were on the dialog
        self.table = self.view.table
        self.btnAddGroup, self.btnSuggest, self.btnReorganize = (
            self.view.btnAddGroup, self.view.btnSuggest, self.view.btnReorganize)

        layout = QVBoxLayout()
        layout.addWidget(self.view)

        buttons = QHBoxLayout()
        self.btnSave = QPushButton("Save")
        self.btnSave.clicked.connect(self.accept)
        self.btnCancel = QPushButton("Cancel")
        self.btnCancel.clicked.connect(self.reject)
        buttons.addWidget(self.btnSave)
        buttons.addWidget(self.btnCancel)
        layout.addLayout(buttons)

        self.setLayout(layout)

    # The view reassigns these (a reorganization replaces them), so read through rather than alias.
    groups = property(lambda self: self.view.groups)
    entries = property(lambda self: self.view.entries)
    needs_recolor = property(lambda self: self.view.needs_recolor)

    def refresh(self):
        self.view.refresh()

    def suggest_colors(self):
        self.view.suggest_colors()

    def reorganize(self):
        self.view.reorganize()

    def get_data(self):
        return self.view.groups, self.view.entries


class ComplexWindow4(QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.groups = {}
        self.entries = []
        self.initUI()

    def initUI(self):
        self.setWindowTitle("🎨 Color Coding 🌈 - Settings")
        self.setGeometry(100, 100, 600, 700)

        # Main layout
        main_layout = QVBoxLayout()

        # Two views of the same data. The groups come first (what most visits are for: colours, and what is in
        # each group); the word list, with the words that have no group, is the second tab.
        self.tabs = QTabWidget()
        self.groups_view = GroupsView({}, [])
        self.groups_view.changed.connect(self.on_groups_changed)
        self.tabs.addTab(self.groups_view, "Groups")

        words_page = QWidget()
        words_layout = QVBoxLayout()
        words_layout.setContentsMargins(0, 0, 0, 0)
        top_layout = QHBoxLayout()
        self.btnAdd = QPushButton("Add Word")
        self.btnAdd.clicked.connect(self.add_word)
        top_layout.addWidget(self.btnAdd)
        words_layout.addLayout(top_layout)

        # Table setup
        self.table = QTableWidget()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Word", "Group", "Color", "Edit", "Delete"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)  # Disable editing cells directly
        self.load_data()
        words_layout.addWidget(self.table)
        words_page.setLayout(words_layout)
        self.tabs.addTab(words_page, "Words")
        self.tabs.setCurrentIndex(0)
        main_layout.addWidget(self.tabs)


        # Buttons at the bottom (changes save automatically, so there is no
        # explicit Save button — "Close" just dismisses the window).
        button_layout = QHBoxLayout()
        self.btnClose = QPushButton("Close")
        self.btnSettings = QPushButton("Font Settings")
        self.btnModifyManually = QPushButton("Modify Manually")
        self.btnShare = QPushButton("Share your Dataset")

        # Connect buttons to their functionalities
        self.btnClose.clicked.connect(self.close)
        self.btnModifyManually.clicked.connect(self.modify_manually)
        self.btnShare.clicked.connect(self.share_functionality)
        self.btnSettings.clicked.connect(self.open_settings_dialog)

        # Adding buttons to the horizontal layout
        button_layout.addWidget(self.btnClose)
        button_layout.addWidget(self.btnSettings)
        button_layout.addWidget(self.btnModifyManually)
        button_layout.addWidget(self.btnShare)

        main_layout.addLayout(button_layout)

        # Container widget
        container = QWidget()
        container.setLayout(main_layout)
        self.setCentralWidget(container)


    def persist(self):
        """Write the current model to disk. Called after every change so the
        window saves automatically."""
        try:
            write_config({"groups": self.groups, "entries": self.entries})
        except Exception as e:
            QMessageBox.critical(self, "Save Error", "Could not save the data.\nError details: " + str(e))

    def modify_manually(self):
        self.manual_editing = ManualEditing(self)  # a child: input still reaches it when this window sits over a modal one
        self.manual_editing.data_saved.connect(self.load_data)
        self.manual_editing.show()
        print("Modify manually activated!")

    def load_data(self):
        config = read_config()
        self.groups = config["groups"]
        self.entries = config["entries"]
        self.refresh_table()

    def refresh_table(self):
        """Show the current groups and words in both views."""
        self.refresh_words()
        self.groups_view.set_data(self.groups, self.entries)

    def refresh_words(self):
        self.table.clearContents()
        self.table.setRowCount(0)
        for entry in self.entries:
            self.add_table_row(entry.get("word", ""), entry.get("group", ""))

    def on_groups_changed(self):
        """An edit in the Groups tab: keep it at once, like every change in this window."""
        self.groups, self.entries = self.groups_view.snapshot()
        self.refresh_words()
        self.persist()
        if self.groups_view.needs_recolor:
            self.groups_view.needs_recolor = False
            remind_to_recolor(self)

    def add_table_row(self, word, group):
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(word))
        self.table.setItem(row, 1, QTableWidgetItem(group))

        # Colour is derived from the group and shown read-only.
        color = group_color(self.groups, group)
        label = color if color else "(ungrouped)"
        if color and group_bold(self.groups, group):
            label += " (bold)"
        color_item = QTableWidgetItem(label)
        if color:
            color_item.setBackground(QColor(color))
        self.table.setItem(row, 2, color_item)

        # Edit button
        btnEdit = QPushButton('Edit')
        btnEdit.clicked.connect(self.edit_word)
        self.table.setCellWidget(row, 3, btnEdit)

        # Delete button
        btnDelete = QPushButton('Delete')
        btnDelete.clicked.connect(self.delete_word)
        self.table.setCellWidget(row, 4, btnDelete)

    def add_word(self):
        dialog = EntryDialog(groups=self.groups, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            word, group = dialog.get_data()
            self.groups = dialog.groups  # may include a newly created group
            if word:
                self.entries.append({"word": word, "group": group})
            self.refresh_table()
            self.persist()

    def edit_word(self):
        button = self.sender()
        if not button:
            return
        row = self.table.indexAt(button.pos()).row()
        if not (0 <= row < len(self.entries)):
            return
        entry = self.entries[row]
        dialog = EntryDialog(entry.get("word", ""), entry.get("group", ""),
                             groups=self.groups, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            word, group = dialog.get_data()
            self.groups = dialog.groups
            if word:
                entry["word"] = word
                entry["group"] = group
            self.refresh_table()
            self.persist()

    def delete_word(self):
        button = self.sender()
        if not button:
            return
        row = self.table.indexAt(button.pos()).row()
        if 0 <= row < len(self.entries):
            del self.entries[row]
            self.refresh_table()
            self.persist()

    def share_functionality(self):
        data_to_share = read_config()
        share_dialog = ShareDialog(data_to_share)
        share_dialog.exec()


    def open_settings_dialog(self):
        self.settings_dialog = SettingsDialog(self)
        self.settings_dialog.show()
    

    
def complex_settings_gui():
    # Opened from Tools > Add-ons > Config, the Add-ons window is application-modal and Qt discards every click on a
    # window that is not its child. So open under it and block it in turn, as Anki's own add-on config dialogs do.
    modal = QApplication.activeModalWidget()
    mw.myWidget = widget = ComplexWindow4(modal)
    if modal is not None:
        widget.setWindowModality(Qt.WindowModality.WindowModal)
    widget.show()
    widget.raise_()
    widget.activateWindow()


# Setup buttons

# On macOS Qt maps "Ctrl" to ⌘; "Meta" maps to the physical Control key, so these
# are Control+Shift+H / Control+Shift+G there (Meta = Windows key elsewhere).
COLOR_ALL_KEYS = "Meta+Shift+H"
SET_GROUP_KEYS = "Meta+Shift+G"


def _tip_with_shortcut(tip, keys):
    """Tooltip text followed by the shortcut in the platform's own notation
    (⌃⇧H on macOS, Meta+Shift+H elsewhere). Anki registers `keys` for the button
    but never adds them to its tooltip, so we spell them out."""
    native = QKeySequence(keys).toString(QKeySequence.SequenceFormat.NativeText)
    return f"{tip} ({native})"


def setupButtons(buttons, editor):
    icon_path = os.path.join(addon_folder,"icon3232.png")
    btn = editor.addButton(icon_path,
                           "foo",
                           performConversion,
                           tip=_tip_with_shortcut("Color words in all fields", COLOR_ALL_KEYS),
                           label = "C",
                           keys = COLOR_ALL_KEYS,
                           rightside=True,
                           )
    buttons.append(btn)

    # Keyboard-driven "set color group" for the current selection. Text-only
    # ("G") button; its real point is the shortcut.
    btn_group = editor.addButton(None,
                                 "colorcoding_setgroup",
                                 open_group_picker,
                                 tip=_tip_with_shortcut("Set color group for selection", SET_GROUP_KEYS),
                                 label="G",
                                 keys=SET_GROUP_KEYS,
                                 rightside=True,
                                 )
    buttons.append(btn_group)


# Launch engine
def _resolve_colored_entries(config):
    """Flatten the config into [{word, group}, ...] for the JS. Ungrouped entries (or entries whose group no
    longer exists or has no colour) are skipped: they stay uncolored."""
    groups = config["groups"]
    return [{"word": entry.get("word", ""), "group": entry.get("group", "")}
            for entry in config["entries"]
            if group_color(groups, entry.get("group", ""))]


_notetypes_with_import = set()  # note types already checked this session


def _editor_note_id(editor):
    """Id of the note the editor shows, or None (a new note, or none loaded). Anki has two editors: the legacy `Editor`
    holds the note (`.note`), `NewEditor` (the Browser and Edit Current with Shift down; the Add window) does not, the
    page does, and Python only knows the id (`.nid`)."""
    note = getattr(editor, "note", None)
    return note.id if note is not None else getattr(editor, "nid", None)


def _with_editor_notetype_id(editor, then):
    """Call `then(note type id)` for the note the editor shows; not at all when it shows none. For a new note in a
    `NewEditor` (no id yet) only the page knows the type, so `then` may run later, from its answer."""
    if hasattr(editor, "note"):
        if editor.note is not None:
            then(editor.note.mid)
    elif nid := _editor_note_id(editor):
        try:
            mid = mw.col.get_note(nid).mid
        except NotFoundError:  # deleted while its editor was still open
            return
        then(mid)
    else:
        editor.get_note_info(lambda info: then(info.mid))


def _ensure_import_for_notetype(mid):
    if mid in _notetypes_with_import:
        return
    try:
        ensure_stylesheet_import(mw.col, [mid])
        _notetypes_with_import.add(mid)
    except Exception as error:  # colouring still works in the editor; only reviewing needs the import
        print("Color Coding Groups: could not add the stylesheet to the note type:", error)


def _ensure_import_for_editor(editor):
    _with_editor_notetype_id(editor, _ensure_import_for_notetype)


# The new editor's page loads a note asynchronously (its `loadNote` returns a promise), yet Anki fires
# `editor_did_load_note` as soon as it has made the call, before the page has put the note's fields on screen. A
# colouring run then lands on the fields of the note being replaced (or on none: the first note of a window only works
# because `initializeAllFields` retries while there are no fields at all). Changing fields mid-load is also unsafe by
# the page's code (not observed): `updateField` stores a field's content in the note the page is loading by then, so
# the old note's text could end up in the new one. This wraps the page's `loadNote` so that it keeps the promise of the
# latest load (`__colorCodingLoad`), which the colouring waits for. Installed from `editor_did_init`, before the first
# note is loaded; harmless to install twice.
_WATCH_LOADS_JS = """
require("anki/ui").loaded.then(function () {
    var original = globalThis.loadNote;
    if (typeof original !== "function" || original.colorCodingWatched) return;
    var watched = function () {
        var promise = original.apply(this, arguments);
        globalThis.__colorCodingLoad = promise;
        return promise;
    };
    watched.colorCodingWatched = true;
    globalThis.loadNote = watched;
});
"""


def watch_note_loads(editor):
    if hasattr(editor, "note"):  # the legacy editor loads a note synchronously: its hook fires when the note is there
        return
    editor.web.eval(_WATCH_LOADS_JS)


def _after_note_load_js(editor, statement):
    """`statement` as JS that runs once the new editor's page has finished loading the note, and only if the page still
    shows the note `editor` was told about. When another note replaced it meanwhile, this hook's deck scope check was for
    the wrong note: that note's own hook decides (and colours it). Nothing runs if no load was seen (the page changed
    under the watcher): a late colouring must never hit stale fields, and the C button still works."""
    nid = _editor_note_id(editor)
    still_shown = f"getNoteInfo().id === {json.dumps(str(nid))}" if nid else "true"  # a new note has no id to compare
    return ("(function () { var load = globalThis.__colorCodingLoad; if (!load) return;"
            f" load.then(function () {{ if ({still_shown}) {{ {statement}; }} }}, function () {{}}); }})()")


def _run_colorizer(editor, init_call, after_load=False):
    webview = editor.web
    js_path = os.path.join(addon_folder, "changer_static.js")
    with open(js_path, "r", encoding="utf-8") as js_file:
        js = js_file.read()
    webview.eval(js)
    config = read_config()
    _ensure_import_for_editor(editor)
    call = (f"{init_call}({json.dumps(_resolve_colored_entries(config))}, "
            f"{json.dumps(colorize.build_css(config['groups']))})")
    webview.eval(_after_note_load_js(editor, call) if after_load else call)


def performConversion(editor):
    # The "C" button / highlight shortcut (Control+Shift+G): colorize every field
    # in the editor, not just the focused one. Also used to re-show colours after
    # assigning a word to a group.
    _run_colorizer(editor, "initializeAllFields")


def _editor_deck_name(editor):
    """Name of the deck the editor's note belongs to (for a new note: the deck picked in the legacy Add window; the new
    Add window keeps it in its page, so there it is None and a deck scope skips auto-colouring)."""
    card = getattr(editor, "card", None)
    nid = _editor_note_id(editor)
    if card is None and nid:
        card_ids = mw.col.card_ids_of_note(nid)
        card = mw.col.get_card(card_ids[0]) if card_ids else None
    if card is not None:
        deck_id = card.odid or card.did  # odid: the home deck of a card sitting in a filtered deck
    else:
        chooser = getattr(editor.parentWindow, "deck_chooser", None)
        deck_id = chooser.selected_deck_id if chooser else None
    return mw.col.decks.name_if_exists(deck_id) if deck_id else None


def colorize_all_fields(editor):
    # On note load: colorize every field, without moving the caret.
    # Off by default — enable in Font Settings ("Automatically color all fields"), optionally only for some decks.
    settings = read_settings()
    if not settings.get("autoColorAllFields", False):
        return
    scope = settings.get("autoColorDecks", [])
    if scope and not colorize.deck_in_scope(_editor_deck_name(editor), scope):
        return
    # The legacy editor's hook fires with the note on screen; the new editor's fires before (see `_WATCH_LOADS_JS`).
    _run_colorizer(editor, "initializeAllFields", after_load=not hasattr(editor, "note"))


# JS that returns the currently selected text, reaching into the editor
# fields' shadow DOM (each field hosts an <anki-editable> in a shadow root).
_GET_SELECTION_JS = """
(function () {
    function pick(root) {
        try {
            if (root && root.getSelection) {
                var sel = root.getSelection();
                if (sel) {
                    var t = sel.toString().trim();
                    if (t) return t;
                }
            }
        } catch (e) {}
        return "";
    }
    var t = pick(document);
    if (t) return t;
    var els = document.querySelectorAll('*');
    for (var i = 0; i < els.length; i++) {
        if (els[i].shadowRoot) {
            t = pick(els[i].shadowRoot);
            if (t) return t;
        }
    }
    return "";
})()
"""


def _color_icon(color):
    """A small square swatch of the given colour for menu entries."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def assign_selection_to_group(editor, group, color=None, bold=None):
    """Grab the editor's selected text and store it under `group`, then recolor.

    For an existing group, leave color/bold as None so its style is kept."""
    def on_text(selected):
        word = (selected or "").strip()
        if not word:
            tooltip("Select a word in a field first.")
            return
        assign_word_to_group(word, group, color, bold)
        performConversion(editor)  # recolor the field so the change shows now
        tooltip(f"Added “{word}” to group “{group}”.")

    editor.web.evalWithCallback(_GET_SELECTION_JS, on_text)


def create_group_and_assign(editor):
    """Prompt for a new group (name + colour + bold), then assign the selection."""
    dialog = GroupPropertiesDialog(parent=editor.parentWindow)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    name, color, bold = dialog.get_data()
    if not name:
        return
    assign_selection_to_group(editor, name, color, bold)


def remind_to_recolor(parent):
    """After words changed group: the notes already coloured keep the old group (and so the old colour, or none for
    a group that no longer exists) until they are coloured again."""
    QMessageBox.information(
        parent, "Reorganize Groups",
        "Saved. Notes that are already coloured keep their old groups until you colour them again:\n\n"
        "• in the Browser: select the notes, then Notes → “Color Coding: color the words in selected notes”\n"
        "• for a whole deck: its gear menu → “Color Coding: color this deck's notes”\n\n"
        "Edit → Undo reverts such a run.")


def _manage_groups_standalone(editor):
    """Open the group manager on the live config (outside the settings window)
    and persist the result. Returns True if changes were saved."""
    config = read_config()
    dialog = GroupManagerDialog(config["groups"], config["entries"],
                                editor.parentWindow)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    groups, entries = dialog.get_data()
    write_config({"groups": groups, "entries": entries})
    if dialog.needs_recolor:
        remind_to_recolor(editor.parentWindow)
    return True


def _pick_group_for_word(editor, word):
    """Show the keyboard-driven picker for `word` and act on the choice:
    assign to an existing group, create a new one, or open the group manager
    (then reopen the picker so the just-managed groups are pickable)."""
    groups = get_groups()
    dialog = GroupPickerDialog(word, groups, parent=editor.parentWindow)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    result = dialog.get_result()

    if result == PICKER_MANAGE:
        if _manage_groups_standalone(editor):
            performConversion(editor)  # colours may have changed
        _pick_group_for_word(editor, word)  # let them pick after managing
        return

    if result == PICKER_NEW:
        propdlg = GroupPropertiesDialog(name=dialog.filter_text(),
                                        parent=editor.parentWindow)
        if propdlg.exec() != QDialog.DialogCode.Accepted:
            return
        group, color, bold = propdlg.get_data()
        if not group:
            return
        assign_word_to_group(word, group, color, bold)
    else:
        group = result
        if not group:
            return
        assign_word_to_group(word, group)

    performConversion(editor)  # recolor the field so the change shows now
    tooltip(f"Added “{word}” to group “{group}”.")


def open_group_picker(editor):
    """Shortcut entry point: grab the selected text, then open the picker."""
    def on_text(selected):
        word = (selected or "").strip()
        if not word:
            tooltip("Select a word in a field first.")
            return
        _pick_group_for_word(editor, word)

    editor.web.evalWithCallback(_GET_SELECTION_JS, on_text)


def on_editor_context_menu(editor_webview, menu):
    editor = editor_webview.editor
    submenu = menu.addMenu("🎨 Set color group")

    groups = get_groups()
    for group in sorted(groups, key=str.lower):
        action = submenu.addAction(_color_icon(group_color(groups, group)), group)
        action.triggered.connect(
            lambda checked=False, g=group: assign_selection_to_group(editor, g)
        )

    if groups:
        submenu.addSeparator()
    new_action = submenu.addAction("Create new group…")
    new_action.triggered.connect(
        lambda checked=False: create_group_and_assign(editor)
    )


# Setup actions
action_settings = QAction("🎨 Color Coding 🌈 ", mw)
qconnect(action_settings.triggered, complex_settings_gui)
mw.form.menuTools.addAction(action_settings)
# The Config button in Tools > Add-ons opens the same window (the add-on has no config.json for Anki to edit).
mw.addonManager.setConfigAction(__name__, complex_settings_gui)


editors = []
def add_to_editors(editor)->None:
    editor = editor.web
    editors.append(editor)

gui_hooks.editor_did_init_buttons.append(setupButtons)
#gui_hooks.editor_did_init.append(setupLiveChanger)
gui_hooks.editor_did_init.append(add_to_editors)
gui_hooks.editor_did_init.append(watch_note_loads)
gui_hooks.editor_will_show_context_menu.append(on_editor_context_menu)
gui_hooks.editor_did_load_note.append(colorize_all_fields)
gui_hooks.profile_did_open.append(_on_profile_open)
gui_hooks.deck_browser_will_show_options_menu.append(on_deck_options_menu)
gui_hooks.browser_menus_did_init.append(on_browser_menus)

