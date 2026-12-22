// Tokenoia in GNOME Shell's top bar: the KDE widget's dials, where a click opens the dashboard and a right click opens
// the menu.
//
// The service works out every number. GetTray and TrayChanged on io.github.tokenoia.Service1 carry what the dials show,
// a label for screen readers, the menu's rows and its Refresh row (tray_doc in src/tokenoia/tray_view.py); this file
// only shows them, with panelView.js for the dials. While it runs it owns io.github.tokenoia.ShellExtension, and the
// service hides its own tray item, so Tokenoia shows once.

import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';
import Gio from 'gi://Gio';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import * as PanelView from './panelView.js';

const SERVICE = 'io.github.tokenoia';
const OBJECT_PATH = '/io/github/tokenoia';
const INTERFACE = 'io.github.tokenoia.Service1';
const PRESENCE = 'io.github.tokenoia.ShellExtension';
const DESKTOP_ID = 'io.github.tokenoia.desktop';
const PLAIN_ICON = 'utilities-system-monitor-symbolic';
const TIMEOUT_MS = 5000;

const TokenoiaButton = GObject.registerClass({
    GTypeName: 'TokenoiaPanelButton',
}, class TokenoiaButton extends PanelMenu.Button {
    _init() {
        super._init(0.5, 'Tokenoia');
        // A click opens the dashboard (vfunc_button_press_event). The menu opens on a right click, a touch, and on
        // Space or Return, which PopupMenu handles itself.
        this._clickGesture?.set_enabled(false);

        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        this._icon = new St.Icon({icon_name: PLAIN_ICON, style_class: 'system-status-icon'});
        this._dials = new St.DrawingArea({y_align: Clutter.ActorAlign.CENTER});
        this._dials.connect('repaint', () => this._drawDials());
        box.add_child(this._icon);
        box.add_child(this._dials);
        this.add_child(box);

        this.menu.addAction('Open dashboard', () => this._openDashboard());
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._rows = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._rows);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());   // the menu hides a separator with no rows
        this._refresh = this.menu.addAction('Refresh', () => this._call('RefreshAll'));
        this._settings = this.menu.addAction('Settings…', () => this._call('PrepareSettings', openSettings,
            e => Main.notifyError("Tokenoia can't open its settings", e.message)));
        this._setTray(null);

        this._cancellable = new Gio.Cancellable();
        this._received = 0;   // the TrayChanged signals received so far
        const bus = Gio.DBus.session;
        this._subscription = bus.signal_subscribe(SERVICE, INTERFACE, 'TrayChanged', OBJECT_PATH, null,
            Gio.DBusSignalFlags.NONE, (_bus, _sender, _path, _iface, _signal, params) => {
                this._received++;
                this._setTray(parse(params.deepUnpack()[0]));
            });
        // The service owns its name before it serves GetTray, so a first call can fail: TrayChanged follows. A call
        // that fails, or times out, after a TrayChanged came in leaves that newer document as it is.
        this._watch = Gio.bus_watch_name_on_connection(bus, SERVICE, Gio.BusNameWatcherFlags.NONE, () => {
            const received = this._received;
            this._call('GetTray', json => this._setTray(parse(json)), () => {
                if (this._received === received)
                    this._setTray(null);
            });
        }, () => this._setTray(null));
        this.connect('destroy', () => {
            this._cancellable.cancel();
            bus.signal_unsubscribe(this._subscription);
            Gio.bus_unwatch_name(this._watch);
        });
    }

    vfunc_button_press_event(event) {
        const button = event.get_button();
        if (button === Clutter.BUTTON_SECONDARY) {
            this.menu.toggle();
            return Clutter.EVENT_STOP;
        }
        if (button === Clutter.BUTTON_PRIMARY || button === Clutter.BUTTON_MIDDLE) {
            this.menu.close();
            this._openDashboard();
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }

    vfunc_touch_event(event) {
        if (event.type() === Clutter.EventType.TOUCH_BEGIN)
            this.menu.toggle();
        return Clutter.EVENT_STOP;
    }

    // Shows the tray document, or Tokenoia as stopped when doc is null. A document without a provider shows the plain
    // icon: the service has no numbers yet.
    _setTray(doc) {
        this._providers = doc?.providers ?? [];
        this._icon.visible = this._providers.length === 0;
        this._dials.visible = !this._icon.visible;
        this._dials.style = `width: ${PanelView.widthOf(this._providers)}px; height: ${PanelView.HEIGHT}px;`;
        this._dials.queue_repaint();
        this.accessible_name = doc?.label ? `Tokenoia ${doc.label}` : 'Tokenoia';

        this._rows.removeAll();
        for (const row of doc ? doc.rows ?? [] : ["Tokenoia isn't running."])
            this._rows.addMenuItem(new PopupMenu.PopupMenuItem(row, {reactive: false, can_focus: false}));
        this._refresh.visible = this._settings.visible = doc !== null;
        if (doc) {
            this._refresh.label.text = doc.refresh?.label ?? 'Refresh';
            this._refresh.setSensitive(doc.refresh?.enabled ?? true);
        }
    }

    _drawDials() {
        const node = this._dials.get_theme_node();
        const scale = this._dials.get_surface_size()[1] / PanelView.HEIGHT;   // below 1 in a theme's lower top bar
        const cr = this._dials.get_context();
        cr.scale(scale, scale);
        PanelView.draw(cr, this._providers, node.get_foreground_color().to_string(), node.get_font().get_family());
        cr.$dispose();
    }

    // Opens the dashboard, or brings its window to the front: GNOME Shell starts it as it starts any app.
    _openDashboard() {
        const app = Shell.AppSystem.get_default().lookup_app(DESKTOP_ID);
        if (app)
            app.activate();
        else
            Main.notifyError("Tokenoia's dashboard isn't installed", 'Run make install-user in your copy of Tokenoia.');
    }

    // Calls a method of the service. onReply gets the string a method returns; onError gets an error, unless the
    // call was cancelled because the button went.
    _call(method, onReply = null, onError = null) {
        Gio.DBus.session.call(SERVICE, OBJECT_PATH, INTERFACE, method, null, null, Gio.DBusCallFlags.NO_AUTO_START,
            TIMEOUT_MS, this._cancellable, (bus, result) => {
                let reply;
                try {
                    reply = bus.call_finish(result).deepUnpack();
                } catch (e) {
                    if (e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        return;
                    Gio.DBusError.strip_remote_error(e);
                    console.warn(`Tokenoia: ${method} failed: ${e.message}`);
                    onError?.(e);
                    return;
                }
                onReply?.(reply[0]);
            });
    }
});

function parse(json) {
    try {
        return JSON.parse(json);
    } catch (e) {
        console.warn(`Tokenoia: the tray document can't be read: ${e.message}`);
        return null;
    }
}

// Opens the settings file in its default app, which GNOME Shell starts with the focus.
function openSettings(uri) {
    try {
        Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
    } catch (e) {
        Main.notifyError("Tokenoia can't open its settings", e.message);
    }
}

export default class TokenoiaExtension extends Extension {
    enable() {
        this._button = new TokenoiaButton();
        Main.panel.addToStatusArea(this.uuid, this._button, 1, 'right');
        // Last, once the dials are in the top bar: the service hides its tray item while this name has an owner.
        this._presence = Gio.bus_own_name_on_connection(Gio.DBus.session, PRESENCE, Gio.BusNameOwnerFlags.NONE,
            null, null);
    }

    disable() {
        Gio.bus_unown_name(this._presence);
        this._button.destroy();
        this._button = null;
    }
}
