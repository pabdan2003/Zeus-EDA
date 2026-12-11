"""Authenticated local bridge for the active NODALAB schematic."""
import hashlib
import json
import math
import re
import os
from pathlib import Path
from queue import Empty, Full, Queue
import secrets
import stat
from tempfile import NamedTemporaryFile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread

from PyQt6.QtCore import QObject, QPointF, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox

from nodalab.engine.mna import MNASolver
from nodalab.ui.items.wire_item import WireItem
from nodalab.ui.scene import CircuitScene

PORT = 18766
CONNECTION_FILE = Path.home() / "Library/Application Support/Torii/NODALAB/connection"
ACTIONS = {"inspect", "delete_selection", "clear_canvas", "create_led", "replace_with_led", "edit", "simulate_dc", "create_rc_741", "create_555_astable"}
EDIT_TYPES = {"R": "Ω", "V": "V", "LED": "A", "GND": ""}


def make_led_scene():
    scene = CircuitScene()
    source = scene.place_component("V", QPointF(-240, 0), "V1", 5.0, "V")
    resistor = scene.place_component("R", QPointF(-40, 0), "R1", 330.0, "Ω")
    led = scene.place_component("LED", QPointF(160, 0), "LED1", 0.0, "A")
    led.led_color = "red"
    ground = scene.place_component("GND", QPointF(60, 160), "GND1")
    neg, pos = source.all_pin_positions_scene()[:2]
    r_in, r_out = resistor.all_pin_positions_scene()[:2]
    anode, cathode = led.all_pin_positions_scene()[:2]
    gnd = ground.all_pin_positions_scene()[0]

    def wire(start, end, source_item=None, source_pin=0, target_item=None, target_pin=0):
        segment = WireItem(start, end, source_item, source_pin, target_item, target_pin)
        scene.addItem(segment)
        scene.wires.append(segment)

    wire(pos, r_in, source, 1, resistor)
    wire(r_out, anode, resistor, 1, led)
    right = QPointF(cathode.x() + 40, cathode.y())
    left = QPointF(neg.x() - 40, neg.y())
    right_return = QPointF(right.x(), gnd.y())
    left_return = QPointF(left.x(), gnd.y())
    wire(cathode, right, led, 1)
    wire(right, right_return)
    wire(right_return, gnd, target_item=ground)
    wire(gnd, left_return, ground)
    wire(left_return, left)
    wire(left, neg, target_item=source)
    return scene


def make_rc_oscillator(window):
    parts = [
        ("V", "V1", -520, -300, 15, "V", ("GND", "VPLUS")),
        ("V", "V2", -520, -200, 15, "V", ("VMINUS", "GND")),
        ("V", "V3", -520, -100, 5, "V", ("GND", "LED5")),
        ("GND", "GND1", -520, 0, None, "", ("GND",)),
        ("LM741", "U1", 0, -220, None, "", ("OUT", "INV", "GND", "VPLUS", "VMINUS")),
        ("C", "C1", -400, 100, 4.7e-6, "F", ("OUT", "RC1")),
        ("C", "C2", 0, 100, 4.7e-6, "F", ("RC1", "RC2")),
        ("C", "C3", 400, 100, 4.7e-6, "F", ("RC2", "RC3")),
        ("R", "R1", -400, 210, 10_000, "Ω", ("RC1", "GND")),
        ("R", "R2", 0, 210, 10_000, "Ω", ("RC2", "GND")),
        ("R", "R3", 400, 210, 10_000, "Ω", ("RC3", "INV")),
        ("R", "RF", 0, 360, 680_000, "Ω", ("OUT", "INV")),
        ("R", "RLIM", 400, 360, 120_000, "Ω", ("LIMIT", "INV")),
        ("D", "D1", 0, 470, None, "", ("OUT", "LIMIT")),
        ("D", "D2", 400, 470, None, "", ("LIMIT", "OUT")),
        ("R", "RB", 800, -260, 10_000, "Ω", ("OUT", "BASE")),
        ("R", "RBIAS", 800, -150, 100_000, "Ω", ("LED5", "BASE")),
        ("BJT_NPN", "Q1", 800, -40, 100, "", ("COL", "GND", "BASE")),
        ("R", "RLED", 800, 100, 680, "Ω", ("LED5", "AN")),
        ("LED", "LED1", 800, 210, None, "", ("AN", "COL")),
    ]
    scene, nets, references = make_labeled_scene(window, "RC", parts)
    resistor = references["RLED"]
    rc_node = nets[f"{references['C1']}__p2"]
    components, errors = window._build_analog_components(scene.components, nets)
    if errors:
        raise ValueError("NODALAB no pudo preparar el oscilador para simular.")
    solver = MNASolver()
    # Perturb the DC equilibrium once. No periodic source drives the oscillator.
    initial = solver.transient_voltage_seed(components, rc_node, 0.010)
    result = solver.solve_transient(components, t_stop=14.0, dt=0.002, adaptive=False,
                                    initial_state=initial, max_runtime_s=15)
    if not result["success"]:
        raise ValueError("NODALAB no pudo completar el análisis transitorio del oscilador.")
    times = result["time"]
    volts = result["voltages"]
    current = (volts[nets[f"{resistor}__p1"]] - volts[nets[f"{resistor}__p2"]]) / 680
    on = current > 0.001
    edges = times[1:][on[1:] & ~on[:-1]]
    settled = edges[edges >= 7]
    if (len(settled) < 3 or times[-1] < 13.99 or float(current.max()) < 0.002
            or float(current.min()) > 0.0001):
        raise ValueError("La simulación no confirmó que el LED parpadeara.")
    frequency = (len(settled) - 1) / float(settled[-1] - settled[0])
    return scene, frequency, float(current.max()) * 1000



def make_labeled_scene(window, family, parts):
    scene = CircuitScene()
    # NODALAB also resolves net labels across sheets.
    prefix = family + secrets.token_hex(3).upper()
    occupied = {item.name for sheet in window._schematic_sheets() for item in sheet["scene"].components}
    references, expected = {}, {}
    for kind, name, x, y, value, unit, labels in parts:
        reference = f"{prefix}_{name}" if name in occupied else name
        item = scene.place_component(kind, QPointF(x, y), reference, value, unit)
        references[name] = item.name
        for index, (pin, net) in enumerate(zip(item.all_pin_positions_scene(), labels)):
            right = pin.x() >= x
            label = scene.place_component("NET_LABEL_OUT" if right else "NET_LABEL_IN",
                                          pin + QPointF(80 if right else -80, 0),
                                          f"{prefix}_N{len(expected) + 1}")
            label.sheet_label = f"{prefix}_{net}"
            wire = WireItem(pin, label.all_pin_positions_scene()[0], item, index, label, 0)
            scene.addItem(wire)
            scene.wires.append(wire)
            expected[f"{item.name}__p{index + 1}"] = "0" if net == "GND" else label.sheet_label

    nets = scene.extract_netlist()
    if any(nets.get(pin) != net for pin, net in expected.items()):
        raise ValueError("NODALAB no pudo confirmar las conexiones del oscilador.")
    return scene, nets, references


def make_555_astable(window):
    parts = [
        ("V", "V1", -400, -200, 5, "V", ("GND", "VCC")),
        ("IC555", "U555", 0, -200, None, "", ("GND", "TIMING", "OUT", "VCC",
                                                       "CONTROL", "TIMING", "DISCH", "VCC")),
        ("R", "RA", -400, 0, 1000, "Ω", ("VCC", "DISCH")),
        ("R", "RB", -400, 120, 68_000, "Ω", ("DISCH", "TIMING")),
        ("C", "CT", 0, 0, 10e-6, "F", ("TIMING", "GND")),
        ("C", "CC", 0, 120, 10e-9, "F", ("CONTROL", "GND")),
        ("GND", "GND1", 0, 240, None, "", ("GND",)),
        ("R", "RLED", 400, -200, 470, "Ω", ("OUT", "ANODE")),
        ("LED", "LED1", 400, -80, None, "", ("ANODE", "GND")),
    ]
    scene, nets, references = make_labeled_scene(window, "T", parts)
    components, errors = window._build_analog_components(scene.components, nets)
    if errors:
        raise ValueError("NODALAB no pudo preparar el NE555 para simular.")
    stop = 5.0
    result = MNASolver().solve_transient(components, t_stop=stop, dt=0.002, adaptive=False, max_runtime_s=15)
    if not result["success"]:
        raise ValueError("NODALAB no pudo completar el análisis transitorio del NE555.")
    resistor = references["RLED"]
    times, volts = result["time"], result["voltages"]
    current = (volts[nets[f"{resistor}__p1"]] - volts[nets[f"{resistor}__p2"]]) / 470
    on = current > 0.001
    edges = times[1:][on[1:] & ~on[:-1]]
    edges = edges[edges > 1.0]
    if (len(edges) < 3 or times[-1] < stop - 0.002
            or float(current.max()) < 0.002 or float(current.min()) > 0.0001):
        raise ValueError("La simulación del NE555 no confirmó que el LED parpadeara.")
    frequency = (len(edges) - 1) / float(edges[-1] - edges[0])
    return scene, frequency, float(current.max()) * 1000


class ToriiBridge(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.server = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._drain)
        self.pending = Queue(maxsize=1)
        menu = window.menuBar().addMenu("Torii")
        menu.addAction("Activar conexión local", self.start)
        menu.addAction("Desactivar conexión local", self.stop)
        QApplication.instance().aboutToQuit.connect(self.stop)
        QTimer.singleShot(0, self.start)

    def start(self):
        if self.server is not None:
            return
        self.pending = Queue(maxsize=1)
        pending = self.pending
        self.token = secrets.token_urlsafe(32)
        authorization = "Bearer " + self.token
        busy = Lock()

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def log_message(self, *_):
                pass

            def _reply(self, status, body):
                payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_POST(self):
                if self.path != "/v1/action":
                    self._reply(404, {"error": "Ruta desconocida."})
                    return
                if self.headers.get("Origin") is not None or self.headers.get("Host") != host:
                    self._reply(403, {"error": "Solo se admite la conexión local con Torii."})
                    return
                provided = self.headers.get("Authorization", "")
                if not secrets.compare_digest(provided.encode(), authorization.encode()):
                    self._reply(401, {"error": "La sesión de NODALAB cambió. Vuelve a intentar la acción."})
                    return
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 8192:
                        raise ValueError
                    request = json.loads(self.rfile.read(size))
                    action = request.get("action")
                    if not isinstance(action, str) or action not in ACTIONS:
                        raise ValueError
                except (ValueError, AttributeError, UnicodeError, TimeoutError):
                    self._reply(400, {"error": "Acción inválida."})
                    return
                if not busy.acquire(blocking=False):
                    self._reply(409, {"error": "NODALAB ya está procesando una acción."})
                    return
                try:
                    done = Event()
                    result = {}
                    try:
                        pending.put_nowait((request, done, result))
                    except Full:
                        self._reply(409, {"error": "NODALAB ya tiene una acción pendiente."})
                        return
                    if done.wait(95):
                        self._reply(200, result)
                    else:
                        done.set()
                        self._reply(504, {"error": "NODALAB no confirmó la acción a tiempo."})
                finally:
                    busy.release()

        try:
            server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        except OSError:
            self.window.statusBar().showMessage("Torii: otra instancia ocupa la conexión local.", 6000)
            return
        host = f"127.0.0.1:{server.server_port}"
        directory = CONNECTION_FILE.parent
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise PermissionError("Ruta de conexión insegura")
            with NamedTemporaryFile(mode="w", dir=directory, delete=False) as temporary:
                temporary.write(self.token)
            try:
                os.replace(temporary.name, CONNECTION_FILE)
            finally:
                Path(temporary.name).unlink(missing_ok=True)
        except OSError:
            server.server_close()
            self.window.statusBar().showMessage("Torii: no se pudo publicar la conexión local.", 6000)
            return
        self.server = server
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.timer.start(60)

    def stop(self):
        self.timer.stop()
        if self.server is not None:
            try:
                CONNECTION_FILE.unlink(missing_ok=True)
            except OSError:
                pass
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def _drain(self):
        try:
            request, done, result = self.pending.get_nowait()
        except Empty:
            return
        if done.is_set():
            return
        try:
            result.update(self._perform(request, done))
        except Exception:
            result["error"] = "NODALAB no pudo completar la acción."
        finally:
            done.set()

    def _revision(self, scene, snapshot):
        payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(str(id(scene)).encode() + payload).hexdigest()

    def _edit(self, scene, request, document, done):
        previous = scene._snapshot()
        if request.get("revision") != self._revision(scene, previous):
            return {"error": "El esquema activo cambió. Vuelve a leerlo antes de editar."}
        operations = request.get("edits")
        if not isinstance(operations, list) or not 1 <= len(operations) <= 12:
            return {"error": "La edición requiere de 1 a 12 operaciones."}
        pin_counts = {item.name: len(item.all_pin_positions_scene()) for item in scene.components}
        types = {item.name: item.comp_type for item in scene.components}
        lines = []
        checked = []
        for edit in operations:
            if not isinstance(edit, dict):
                return {"error": "Operación inválida."}
            kind, target = edit.get("kind"), edit.get("target")
            if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,23}", target):
                return {"error": "Nombre de componente inválido."}
            if kind in ("add", "set_value"):
                part = edit.get("type") if kind == "add" else types.get(target)
                if not isinstance(part, str) or part not in EDIT_TYPES or (kind == "add" and target in pin_counts):
                    return {"error": f"No puedo aplicar esa edición a {target}."}
                value = edit.get("value")
                if type(value) not in (float, int) or not -1e9 <= value <= 1e9:
                    return {"error": f"Valor inválido para {target}."}
                if part == "R" and value <= 0 or part in ("LED", "GND") and (kind != "add" or value != 0):
                    return {"error": f"Valor inválido para {target}."}
                if kind == "add":
                    pin_counts[target] = 1 if part == "GND" else 2
                    types[target] = part
                lines.append(f"{'Añadir' if kind == 'add' else 'Cambiar'} {target} ({part}) a {value:g} {EDIT_TYPES[part]}")
                checked.append((kind, target, part, value))
            elif kind == "connect":
                other, pin, other_pin = edit.get("other"), edit.get("pin"), edit.get("other_pin")
                if not isinstance(other, str) or target == other or type(pin) is not int or type(other_pin) is not int:
                    return {"error": "Terminal inválido."}
                if not 1 <= pin <= pin_counts.get(target, 0) or not 1 <= other_pin <= pin_counts.get(other, 0):
                    return {"error": "El terminal solicitado no existe en esta hoja."}
                lines.append(f"Conectar {target} p{pin} con {other} p{other_pin}")
                checked.append((kind, target, other, (pin - 1, other_pin - 1)))
            else:
                return {"error": "Operación de edición desconocida."}

        if not self._confirm(f"¿Editar la hoja activa de «{document}»?", "\n".join(lines)) or done.is_set():
            return {"message": "Edición cancelada en NODALAB.", "cancelled": True}
        if self.window.scene is not scene or scene._snapshot() != previous:
            return {"error": "El esquema cambió durante la confirmación."}
        by_name = {item.name: item for item in scene.components}
        start = scene.itemsBoundingRect().topRight() + QPointF(160, 80)
        try:
            for kind, target, part, value in checked:
                if kind == "add":
                    component = scene.place_component(part, start, target, value, EDIT_TYPES[part])
                    if component is None:
                        raise ValueError("No se pudo añadir el componente.")
                    by_name[target] = component
                    start += QPointF(0, 160)
                elif kind == "set_value":
                    by_name[target].prepareGeometryChange()
                    by_name[target].value = value
                    by_name[target].update()
                else:
                    left, right = by_name[target], by_name[part]
                    pin, other_pin = value
                    a, b = left.all_pin_positions_scene()[pin], right.all_pin_positions_scene()[other_pin]
                    wire = WireItem(a, b, left, pin, right, other_pin)
                    scene.addItem(wire)
                    scene.wires.append(wire)
            nets = scene.extract_netlist()
            for kind, target, other, pins in checked:
                if kind == "connect":
                    pin, other_pin = pins
                    if nets.get(f"{target}__p{pin+1}") != nets.get(f"{other}__p{other_pin+1}"):
                        raise ValueError("NODALAB no detectó la conexión solicitada.")
        except (ValueError, IndexError, KeyError) as error:
            scene._restore(previous)
            return {"error": str(error)}
        except Exception:
            scene._restore(previous)
            raise
        scene.push_undo(previous)
        return {"message": "NODALAB aplicó la edición. Puedes deshacerla.", "applied": lines}

    def _perform(self, request, done):
        action = request["action"]
        window = self.window
        scene = window.scene
        if action == "create_555_astable":
            try:
                oscillator, frequency, peak = make_555_astable(window)
            except ValueError as error:
                return {"error": str(error)}
            if done.is_set():
                return {"error": "La solicitud de Torii expiró."}
            window._add_sheet("NE555 astable con LED", scene=oscillator)
            window.view.centerOn(oscillator.itemsBoundingRect().center())
            message = (f"NODALAB creó la hoja «NE555 astable con LED» con 5 V, RA de 1 kΩ, "
                       f"RB de 68 kΩ, un condensador de temporización de 10 µF y una resistencia "
                       f"de 470 Ω para el LED. La simulación transitoria midió {frequency:.2f} Hz "
                       f"y un pico de {peak:.2f} mA por el LED.")
            window.results_text.setPlainText(message)
            return {"message": message}
        if action == "create_rc_741":
            try:
                oscillator, frequency, peak = make_rc_oscillator(window)
            except ValueError as error:
                return {"error": str(error)}
            if done.is_set():
                return {"error": "La solicitud de Torii expiró."}
            window._add_sheet("Oscilador RC con LM741 y LED", scene=oscillator)
            window.view.centerOn(oscillator.itemsBoundingRect().center())
            message = (f"Creé la hoja «Oscilador RC con LM741 y LED»: tres etapas de 10 kΩ y 4,7 µF, "
                       f"LM741 a ±15 V y un transistor NPN para el LED. La simulación transitoria, "
                       f"con una perturbación inicial de 10 mV, midió {frequency:.2f} Hz "
                       f"y un pico de {peak:.2f} mA por el LED.")
            window.results_text.setPlainText(message)
            return {"message": message}
        if action == "create_led":
            led_scene = make_led_scene()
            if done.is_set():
                return {"error": "La solicitud de Torii expiró."}
            window._add_sheet("LED en serie", scene=led_scene)
            window.view.centerOn(led_scene.itemsBoundingRect().center())
            return {"message": "NODALAB creó la hoja «LED en serie» con una fuente de 5 V, una resistencia de 330 Ω, un LED rojo y tierra. El circuito anterior sigue en su hoja."}
        if scene is None or window._is_pcb_tab():
            return {"error": "Abre una hoja de esquema en NODALAB."}
        items = set(scene.components + scene.wires)
        document = Path(window._current_file).name if window._current_file else "Sin guardar"
        if action == "edit":
            return self._edit(scene, request, document, done)

        if action == "simulate_dc":
            if request.get("revision") != self._revision(scene, scene._snapshot()):
                return {"error": "El esquema activo cambió. Vuelve a leerlo antes de simular."}
            if not scene.components or any(item.comp_type not in EDIT_TYPES for item in scene.components):
                return {"error": "Esta simulación DC admite fuentes V, resistencias, LED y tierra en la hoja activa."}
            if len(scene.components) > 100 or len(scene.wires) > 300:
                return {"error": "La hoja supera el tamaño admitido por esta simulación de Torii."}
            wires = scene.extract_netlist()
            components, errors = window._build_analog_components(scene.components, wires)
            if errors or not components:
                return {"error": "; ".join(errors) or "No hay componentes que simular."}
            result = MNASolver().solve_dc(components)
            if not result["success"]:
                return {"error": str(result["error"])}
            volts = result["voltages"]
            if not all(math.isfinite(float(value)) for value in volts.values()):
                return {"error": "NODALAB no obtuvo un resultado DC finito."}
            currents = {}
            for part in scene.components:
                if part.comp_type != "R" or part.value <= 0:
                    continue
                first = part.node1.strip() or wires.get(f"{part.name}__p1")
                second = part.node2.strip() or wires.get(f"{part.name}__p2")
                if first in volts and second in volts:
                    currents[part.name] = (volts[first] - volts[second]) / part.value
            return {"voltages": volts, "resistorCurrents": currents}

        if action == "replace_with_led":
            previous = scene._snapshot()
            if not self._confirm(
                f"¿Convertir la hoja activa de «{document}» en un circuito LED?",
                f"NODALAB reemplazará {len(items)} componentes y segmentos por una fuente de 5 V, una resistencia de 330 Ω, un LED rojo y tierra. Puedes deshacer el cambio.",
            ) or done.is_set():
                return {"message": "Conversión cancelada en NODALAB."}
            if window.scene is not scene or scene._snapshot() != previous:
                return {"error": "El circuito cambió. Vuelve a solicitar la acción."}
            replacement = make_led_scene()._snapshot()
            try:
                scene._restore(replacement)
            except Exception:
                scene._restore(previous)
                raise
            scene.push_undo(previous)
            window.view.centerOn(scene.itemsBoundingRect().center())
            return {"message": "NODALAB dejó la hoja activa con una fuente de 5 V, una resistencia de 330 Ω y un LED rojo en serie, con retorno a tierra. Puedes deshacer el cambio en NODALAB."}

        if action == "inspect":
            selected = set(scene.selectedItems())
            nets = scene.extract_netlist()
            return {
                "document": document,
                "revision": self._revision(scene, scene._snapshot()),
                "components": [
                    {"name": item.name, "type": item.comp_type,
                     "value": str(item.value)[:100], "selected": item in selected,
                     "pinCount": len(item.all_pin_positions_scene())}
                    for item in scene.components[:35]
                ],
                "connections": dict(list(nets.items())[:100]),
                "wireCount": len(scene.wires),
                "truncated": len(scene.components) > 35 or len(nets) > 100,
            }

        selected = items if action == "clear_canvas" else items.intersection(scene.selectedItems())
        if not selected:
            return {"message": "No hay elementos que borrar en el alcance solicitado."}
        names = ", ".join(sorted(getattr(item, "name", "cable") for item in selected)[:8])
        if not self._confirm(
            f"¿Borrar {len(selected)} elementos de la hoja activa de «{document}»?",
            f"{names}\nNODALAB añadirá este cambio al historial de deshacer.",
        ) or done.is_set():
            return {"message": "Borrado cancelado en NODALAB."}
        if window.scene is not scene or set(scene.components + scene.wires) != items:
            return {"error": "El circuito cambió. Vuelve a solicitar la acción."}
        scene.clearSelection()
        for item in selected:
            item.setSelected(True)
        if set(scene.selectedItems()) != selected:
            return {"error": "NODALAB no pudo seleccionar todos los elementos solicitados."}
        scene.delete_selected()
        return {"message": f"NODALAB borró {len(selected)} elementos de la hoja activa. Puedes deshacer el cambio en NODALAB."}


    def _confirm(self, question, details):
        self.window.raise_()
        self.window.activateWindow()
        box = QMessageBox(QMessageBox.Icon.Question, "Confirmar acción de Torii", question,
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self.window)
        box.setInformativeText(details)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        QTimer.singleShot(90000, box.reject)
        return box.exec() == QMessageBox.StandardButton.Yes
