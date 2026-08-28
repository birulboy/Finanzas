import sqlite3
import os
import shutil
import glob
import sys
import subprocess
import threading
import requests
from datetime import datetime
import customtkinter as ctk
from tkinter import ttk, filedialog

# ==========================================
# CONFIGURACIÓN DE ACTUALIZACIONES
# ==========================================
VERSION_ACTUAL = "v1.0.0"
REPO = "birulboy/Finanzas" # Reemplazar con el usuario/repo real de GitHub

class ControladorFinanzas:
    def __init__(self, db_name="finanzas.db"):
        self.app_data_dir = os.path.join(os.getenv('APPDATA', os.path.expanduser("~")), "CuadernoFinanzas")
        if not os.path.exists(self.app_data_dir):
            os.makedirs(self.app_data_dir)
            
        self.db_name = os.path.join(self.app_data_dir, db_name)
        self.respaldos_dir = os.path.join(self.app_data_dir, "respaldos")
        
        # Migración automática
        db_local = os.path.join(os.getcwd(), db_name)
        if os.path.exists(db_local) and not os.path.exists(self.db_name):
            try: shutil.move(db_local, self.db_name)
            except Exception: pass
            
        respaldos_local = os.path.join(os.getcwd(), "respaldos")
        if os.path.exists(respaldos_local) and not os.path.exists(self.respaldos_dir):
            try: shutil.move(respaldos_local, self.respaldos_dir)
            except Exception: pass

        self._crear_tabla()
        self._verificar_respaldo_mensual()

    def _ejecutar(self, query, parametros=()):
        with sqlite3.connect(self.db_name) as conn:
            cursor = conn.cursor()
            cursor.execute(query, parametros)
            conn.commit()
            return cursor

    def _crear_tabla(self):
        query = """
        CREATE TABLE IF NOT EXISTS transacciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            tipo TEXT CHECK(tipo IN ('Entrada', 'Salida')),
            monto REAL,
            concepto TEXT,
            saldo_resultante REAL
        )
        """
        self._ejecutar(query)

    def _verificar_respaldo_mensual(self):
        if not os.path.exists(self.respaldos_dir):
            os.makedirs(self.respaldos_dir)
            
        mes_actual = datetime.now().strftime("%Y_%m")
        nombre_respaldo = os.path.join(self.respaldos_dir, f"finanzas_auto_{mes_actual}.db")
        
        if not os.path.exists(nombre_respaldo) and os.path.exists(self.db_name):
            try:
                shutil.copy2(self.db_name, nombre_respaldo)
            except Exception:
                pass

    def obtener_totales(self):
        query_entradas = "SELECT SUM(monto) FROM transacciones WHERE tipo = 'Entrada'"
        query_salidas = "SELECT SUM(monto) FROM transacciones WHERE tipo = 'Salida'"
        
        entradas = self._ejecutar(query_entradas).fetchone()[0] or 0.0
        salidas = self._ejecutar(query_salidas).fetchone()[0] or 0.0
        
        saldo_disponible = entradas - salidas
        return entradas, salidas, saldo_disponible

    def registrar_transaccion(self, tipo, monto, concepto):
        if monto <= 0:
            raise ValueError("El monto debe ser mayor a cero.")
        
        _, _, saldo_actual = self.obtener_totales()
        
        if tipo == 'Entrada':
            saldo_resultante = saldo_actual + monto
        elif tipo == 'Salida':
            saldo_resultante = saldo_actual - monto
        else:
            raise ValueError("El tipo debe ser 'Entrada' o 'Salida'.")

        query = """
        INSERT INTO transacciones (tipo, monto, concepto, saldo_resultante)
        VALUES (?, ?, ?, ?)
        """
        self._ejecutar(query, (tipo, monto, concepto, saldo_resultante))

    def recalcular_saldos(self):
        cursor = self._ejecutar("SELECT id, tipo, monto FROM transacciones ORDER BY id ASC")
        filas = cursor.fetchall()
        saldo_disponible = 0.0
        for fila in filas:
            t_id, tipo, monto = fila
            if tipo == 'Entrada':
                saldo_disponible += monto
            else:
                saldo_disponible -= monto
            self._ejecutar("UPDATE transacciones SET saldo_resultante = ? WHERE id = ?", (saldo_disponible, t_id))

    def actualizar_transaccion(self, t_id, tipo, monto, concepto):
        query = "UPDATE transacciones SET tipo = ?, monto = ?, concepto = ? WHERE id = ?"
        self._ejecutar(query, (tipo, monto, concepto, t_id))
        self.recalcular_saldos()

    def eliminar_transaccion(self, t_id):
        self._ejecutar("DELETE FROM transacciones WHERE id = ?", (t_id,))
        self.recalcular_saldos()

    def obtener_historial(self, limit, offset):
        query = """
        SELECT id, fecha_hora, tipo, monto, concepto, saldo_resultante 
        FROM transacciones 
        ORDER BY id DESC 
        LIMIT ? OFFSET ?
        """
        cursor = self._ejecutar(query, (limit, offset))
        return cursor.fetchall()

    def obtener_total_registros(self):
        query = "SELECT COUNT(*) FROM transacciones"
        cursor = self._ejecutar(query)
        return cursor.fetchone()[0]


class AppFinanzas(ctk.CTk):
    def __init__(self):
        super().__init__()

        self.title("Libro de Cuentas")
        self.geometry("1100x700")
        self.minsize(950, 650)
        
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")

        self.db = ControladorFinanzas()

        self.registros_por_pagina = 14
        self.pagina_actual = 1
        
        self.timer_notificacion = None
        
        self.modo_edicion = False
        self.id_edicion = None
        self.esperando_confirmacion_eliminar = False
        self.timer_eliminar = None
        self.esperando_confirmacion_restaurar = False
        self.timer_restaurar = None

        self._configurar_interfaz()
        self._mostrar_pantalla("principal")

    def _configurar_interfaz(self):
        self.container = ctk.CTkFrame(self, fg_color="transparent")
        self.container.pack(fill="both", expand=True, padx=10, pady=10)

        self._crear_pantalla_principal()
        self._crear_pantalla_registro()
        self._crear_pantalla_respaldos()
        self._crear_pantalla_detalles()

        self.lbl_notif = ctk.CTkLabel(self, text="", font=("Roboto", 14, "bold"))
        self.lbl_notif.pack(side="bottom", pady=5)

    def _mostrar_pantalla(self, nombre):
        self.frame_principal.pack_forget()
        self.frame_registro.pack_forget()
        self.frame_respaldos.pack_forget()
        self.frame_detalles.pack_forget()

        if nombre == "principal":
            self._actualizar_dashboard()
            self._cargar_historial()
            self.frame_principal.pack(fill="both", expand=True)
        elif nombre == "registro":
            self.frame_registro.pack(fill="both", expand=True)
            self.entry_monto.focus_set()
        elif nombre == "respaldos":
            self._cargar_lista_respaldos()
            self.frame_respaldos.pack(fill="both", expand=True)
        elif nombre == "detalles":
            self.frame_detalles.pack(fill="both", expand=True)

    # ==========================================
    # PANTALLA PRINCIPAL (SPLIT: CUADERNO / DASHBOARD)
    # ==========================================
    def _crear_pantalla_principal(self):
        self.frame_principal = ctk.CTkFrame(self.container, fg_color="transparent")
        self.frame_principal.grid_columnconfigure(0, weight=7)
        self.frame_principal.grid_columnconfigure(1, weight=3)
        self.frame_principal.grid_rowconfigure(0, weight=1)

        # LADO IZQUIERDO: EL CUADERNO
        self.panel_izq = ctk.CTkFrame(self.frame_principal, fg_color="#FDFAF0", corner_radius=5, border_width=1, border_color="#D5D8DC")
        self.panel_izq.grid(row=0, column=0, sticky="nsew", padx=(0, 15))
        
        self.linea_roja = ctk.CTkFrame(self.panel_izq, fg_color="#E74C3C", width=3)
        self.linea_roja.pack(side="left", fill="y", padx=(50, 0))

        self.contenido_cuaderno = ctk.CTkFrame(self.panel_izq, fg_color="transparent")
        self.contenido_cuaderno.pack(side="left", fill="both", expand=True, padx=(10, 20), pady=20)
        
        titulo_frame = ctk.CTkFrame(self.contenido_cuaderno, fg_color="transparent")
        titulo_frame.pack(fill="x", pady=(0, 15))
        ctk.CTkLabel(titulo_frame, text="Apuntes de Movimientos", font=("Georgia", 22, "bold", "italic"), text_color="#2C3E50").pack(side="left")
        ctk.CTkLabel(titulo_frame, text="✍️", font=("Roboto", 20)).pack(side="left", padx=10)
        ctk.CTkLabel(titulo_frame, text="(Doble clic para ver detalle)", font=("Roboto", 12), text_color="#7F8C8D").pack(side="right", anchor="s")

        style = ttk.Style()
        style.theme_use("default")
        style.configure("Treeview", 
                        background="#FDFAF0", 
                        foreground="#1B2631", 
                        rowheight=40, 
                        fieldbackground="#FDFAF0", 
                        bordercolor="#FDFAF0", 
                        borderwidth=0, 
                        font=("Roboto", 12))
        style.map('Treeview', background=[('selected', '#D6EAF8')])
        style.configure("Treeview.Heading", 
                        background="#FDFAF0", 
                        foreground="#7F8C8D", 
                        relief="flat", 
                        font=("Roboto", 11, "bold"))
        
        columnas = ("Fecha", "Monto", "Concepto", "Saldo")
        self.tree = ttk.Treeview(self.contenido_cuaderno, columns=columnas, show="headings", height=self.registros_por_pagina)
        
        self.tree.heading("Fecha", text="FECHA")
        self.tree.column("Fecha", width=120, anchor="w")
        self.tree.heading("Monto", text="MONTO")
        self.tree.column("Monto", width=120, anchor="w")
        self.tree.heading("Concepto", text="CONCEPTO / DETALLE")
        self.tree.column("Concepto", width=300, anchor="w", stretch=True)
        self.tree.heading("Saldo", text="DISPONIBLE")
        self.tree.column("Saldo", width=120, anchor="e")

        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<Double-1>", self._abrir_detalles)

        self.frame_acciones = ctk.CTkFrame(self.contenido_cuaderno, fg_color="transparent")
        self.frame_acciones.pack(fill="x", pady=(20, 0))
        
        self.btn_registrar = ctk.CTkButton(self.frame_acciones, text="➕ Nuevo Apunte", font=("Roboto", 14, "bold"), fg_color="#2980B9", hover_color="#3498DB", width=140, command=self._preparar_nuevo_registro)
        self.btn_registrar.pack(side="left")

        self.btn_editar = ctk.CTkButton(self.frame_acciones, text="✏️ Editar", state="disabled", fg_color="#8E44AD", hover_color="#9B59B6", width=80, command=self._preparar_edicion)
        self.btn_editar.pack(side="left", padx=10)

        self.btn_eliminar = ctk.CTkButton(self.frame_acciones, text="🗑️ Borrar", state="disabled", fg_color="#E74C3C", hover_color="#C0392B", width=80, command=self._confirmar_eliminar)
        self.btn_eliminar.pack(side="left")

        self.frame_paginacion = ctk.CTkFrame(self.frame_acciones, fg_color="transparent")
        self.frame_paginacion.pack(side="right")
        
        self.btn_anterior = ctk.CTkButton(self.frame_paginacion, text="<", width=30, fg_color="#BDC3C7", hover_color="#A6ACAF", text_color="black", command=self._pagina_anterior)
        self.btn_anterior.pack(side="left", padx=5)
        self.lbl_pagina = ctk.CTkLabel(self.frame_paginacion, text="Pág 1", font=("Roboto", 12, "bold"), text_color="#7F8C8D")
        self.lbl_pagina.pack(side="left", padx=10)
        self.btn_siguiente = ctk.CTkButton(self.frame_paginacion, text=">", width=30, fg_color="#BDC3C7", hover_color="#A6ACAF", text_color="black", command=self._pagina_siguiente)
        self.btn_siguiente.pack(side="left", padx=5)

        # LADO DERECHO: DASHBOARD
        self.panel_der = ctk.CTkFrame(self.frame_principal, fg_color="#F2F4F4", corner_radius=15)
        self.panel_der.grid(row=0, column=1, sticky="nsew")
        
        ctk.CTkLabel(self.panel_der, text="📊 Mi Billetera", font=("Roboto", 22, "bold"), text_color="#2C3E50").pack(pady=(30, 20))
        
        self.box_saldo = ctk.CTkFrame(self.panel_der, fg_color="#EBF5FB", corner_radius=10)
        self.box_saldo.pack(fill="x", padx=20, pady=10)
        ctk.CTkLabel(self.box_saldo, text="Saldo Disponible", font=("Roboto", 14), text_color="#154360").pack(pady=(15, 0))
        self.lbl_saldo_actual = ctk.CTkLabel(self.box_saldo, text="$0.00", font=("Roboto", 36, "bold"), text_color="#154360")
        self.lbl_saldo_actual.pack(pady=(0, 20))

        self.box_ingresos = ctk.CTkFrame(self.panel_der, fg_color="#E8F8F5", corner_radius=10)
        self.box_ingresos.pack(fill="x", padx=20, pady=10)
        ctk.CTkLabel(self.box_ingresos, text="↑ Total Recibido", font=("Roboto", 13), text_color="#117A65").pack(pady=(10, 0))
        self.lbl_total_ingresos = ctk.CTkLabel(self.box_ingresos, text="$0.00", font=("Roboto", 22, "bold"), text_color="#117A65")
        self.lbl_total_ingresos.pack(pady=(0, 10))

        self.box_gastos = ctk.CTkFrame(self.panel_der, fg_color="#FDEDEC", corner_radius=10)
        self.box_gastos.pack(fill="x", padx=20, pady=10)
        ctk.CTkLabel(self.box_gastos, text="↓ Total Gastado", font=("Roboto", 13), text_color="#922B21").pack(pady=(10, 0))
        self.lbl_total_gastos = ctk.CTkLabel(self.box_gastos, text="$0.00", font=("Roboto", 22, "bold"), text_color="#922B21")
        self.lbl_total_gastos.pack(pady=(0, 10))
        
        ctk.CTkFrame(self.panel_der, fg_color="transparent").pack(fill="y", expand=True)

        self.btn_ir_respaldos = ctk.CTkButton(self.panel_der, text="🛡️ Configuración y Respaldos", fg_color="#BDC3C7", hover_color="#A6ACAF", text_color="#2C3E50", font=("Roboto", 13, "bold"), command=lambda: self._mostrar_pantalla("respaldos"))
        self.btn_ir_respaldos.pack(pady=30, padx=20, fill="x")

    # ==========================================
    # PANTALLA REGISTRO / EDICIÓN
    # ==========================================
    def _crear_pantalla_registro(self):
        self.frame_registro = ctk.CTkFrame(self.container, fg_color="#F9F9F9", corner_radius=15)
        self.frame_registro.grid_columnconfigure(0, weight=1)
        self.frame_registro.grid_rowconfigure(2, weight=1)
        
        self.lbl_titulo_registro = ctk.CTkLabel(self.frame_registro, text="Registrar Movimiento", font=("Roboto", 26, "bold"), text_color="#2C3E50")
        self.lbl_titulo_registro.grid(row=0, column=0, pady=(40, 5))

        self.lbl_fecha_edicion = ctk.CTkLabel(self.frame_registro, text="", font=("Roboto", 14), text_color="#7F8C8D")
        self.lbl_fecha_edicion.grid(row=1, column=0, pady=(0, 15))

        form_frame = ctk.CTkFrame(self.frame_registro, fg_color="white", corner_radius=10)
        form_frame.grid(row=2, column=0, pady=10, padx=80, sticky="nsew")
        form_frame.grid_columnconfigure(1, weight=1)
        form_frame.grid_rowconfigure(2, weight=1)

        ctk.CTkLabel(form_frame, text="Tipo de Movimiento:", font=("Roboto", 15, "bold"), text_color="black").grid(row=0, column=0, padx=30, pady=(40, 20), sticky="w")
        self.seg_tipo = ctk.CTkSegmentedButton(form_frame, values=["Ingreso (+)", "Gasto (-)"], font=("Roboto", 15), selected_color="#2980B9", selected_hover_color="#3498DB")
        self.seg_tipo.grid(row=0, column=1, padx=30, pady=(40, 20), sticky="ew")
        self.seg_tipo.set("Gasto (-)")

        ctk.CTkLabel(form_frame, text="Monto ($):", font=("Roboto", 15, "bold"), text_color="black").grid(row=1, column=0, padx=30, pady=20, sticky="w")
        
        frame_monto = ctk.CTkFrame(form_frame, fg_color="transparent")
        frame_monto.grid(row=1, column=1, padx=30, pady=20, sticky="ew")
        frame_monto.grid_columnconfigure(0, weight=1)
        
        self.entry_monto = ctk.CTkEntry(frame_monto, placeholder_text="Ej: 400000", font=("Roboto", 15), height=40)
        self.entry_monto.grid(row=0, column=0, sticky="ew")
        self.entry_monto.bind("<KeyRelease>", self._format_monto_dinamico)
        
        self.lbl_monto_format = ctk.CTkLabel(frame_monto, text="", font=("Roboto", 14, "bold"), text_color="#27AE60")
        self.lbl_monto_format.grid(row=1, column=0, sticky="w", pady=(5,0))

        ctk.CTkLabel(form_frame, text="Detalle / Concepto:", font=("Roboto", 15, "bold"), text_color="black").grid(row=2, column=0, padx=30, pady=(20, 40), sticky="nw")
        self.entry_concepto = ctk.CTkTextbox(form_frame, font=("Roboto", 15), border_width=2, border_color="#E5E7E9", fg_color="#FDFEFE")
        self.entry_concepto.grid(row=2, column=1, padx=30, pady=(20, 40), sticky="nsew")

        botones_frame = ctk.CTkFrame(self.frame_registro, fg_color="transparent")
        botones_frame.grid(row=3, column=0, pady=40)
        
        self.btn_guardar = ctk.CTkButton(botones_frame, text="💾 Guardar Cambios", font=("Roboto", 16, "bold"), height=45, width=200, fg_color="#27AE60", hover_color="#2ECC71", command=self._procesar_formulario)
        self.btn_guardar.pack(side="left", padx=20)
        
        self.btn_cancelar = ctk.CTkButton(botones_frame, text="❌ Cancelar", font=("Roboto", 16, "bold"), height=45, width=200, fg_color="#7F8C8D", hover_color="#95A5A6", command=lambda: self._mostrar_pantalla("principal"))
        self.btn_cancelar.pack(side="left", padx=20)

    # ==========================================
    # PANTALLA DETALLES
    # ==========================================
    def _crear_pantalla_detalles(self):
        self.frame_detalles = ctk.CTkFrame(self.container, fg_color="#F9F9F9", corner_radius=15)
        
        header = ctk.CTkFrame(self.frame_detalles, fg_color="transparent")
        header.pack(fill="x", padx=20, pady=20)
        
        ctk.CTkButton(header, text="⬅ Volver al Cuaderno", width=80, fg_color="#BDC3C7", text_color="black", hover_color="#A6ACAF", command=lambda: self._mostrar_pantalla("principal")).pack(side="left")
        ctk.CTkLabel(header, text="📖 Visor de Apunte", font=("Roboto", 24, "bold"), text_color="#2C3E50").pack(side="left", padx=20)
        
        self.box_detalles = ctk.CTkFrame(self.frame_detalles, fg_color="white", corner_radius=10)
        self.box_detalles.pack(fill="both", expand=True, padx=60, pady=10)
        
        self.lbl_detalle_fecha = ctk.CTkLabel(self.box_detalles, text="Fecha: ", font=("Roboto", 18), text_color="#2C3E50")
        self.lbl_detalle_fecha.pack(anchor="w", padx=40, pady=(40, 10))
        
        self.lbl_detalle_tipo = ctk.CTkLabel(self.box_detalles, text="Tipo: ", font=("Roboto", 18), text_color="#2C3E50")
        self.lbl_detalle_tipo.pack(anchor="w", padx=40, pady=10)
        
        self.lbl_detalle_monto = ctk.CTkLabel(self.box_detalles, text="Monto: ", font=("Roboto", 22, "bold"))
        self.lbl_detalle_monto.pack(anchor="w", padx=40, pady=10)
        
        ctk.CTkLabel(self.box_detalles, text="Detalle Completo:", font=("Roboto", 18, "bold"), text_color="#2C3E50").pack(anchor="w", padx=40, pady=(20, 5))
        self.txt_detalle_concepto = ctk.CTkTextbox(self.box_detalles, font=("Roboto", 16), fg_color="#FDFEFE", border_width=2, border_color="#E5E7E9")
        self.txt_detalle_concepto.pack(fill="both", expand=True, padx=40, pady=(0, 40))

    # ==========================================
    # PANTALLA RESPALDOS Y ACTUALIZACIONES
    # ==========================================
    def _crear_pantalla_respaldos(self):
        self.frame_respaldos = ctk.CTkFrame(self.container, fg_color="#F9F9F9", corner_radius=15)
        self.frame_respaldos.grid_columnconfigure(0, weight=1)
        self.frame_respaldos.grid_rowconfigure(2, weight=1)

        header_frame = ctk.CTkFrame(self.frame_respaldos, fg_color="transparent")
        header_frame.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 10))
        
        btn_volver = ctk.CTkButton(header_frame, text="⬅ Volver", width=80, fg_color="#BDC3C7", text_color="black", hover_color="#A6ACAF", command=lambda: self._mostrar_pantalla("principal"))
        btn_volver.pack(side="left")
        
        ctk.CTkLabel(header_frame, text="🛡️ Configuración de la App", font=("Roboto", 24, "bold"), text_color="#2C3E50").pack(side="left", padx=30)

        ctk.CTkLabel(self.frame_respaldos, text="La app crea una copia mensual automáticamente. También puedes crear y exportar respaldos.", font=("Roboto", 14), text_color="#7F8C8D").grid(row=1, column=0, pady=(0, 10))

        self.frame_tree_respaldos = ctk.CTkFrame(self.frame_respaldos, fg_color="white")
        self.frame_tree_respaldos.grid(row=2, column=0, padx=30, pady=10, sticky="nsew")
        self.frame_tree_respaldos.grid_columnconfigure(0, weight=1)
        self.frame_tree_respaldos.grid_rowconfigure(0, weight=1)

        columnas_respaldos = ("Fecha", "Tipo", "Nombre", "Tamaño")
        self.tree_respaldos = ttk.Treeview(self.frame_tree_respaldos, columns=columnas_respaldos, show="headings")
        self.tree_respaldos.heading("Fecha", text="Fecha de Creación")
        self.tree_respaldos.column("Fecha", width=160, anchor="center")
        self.tree_respaldos.heading("Tipo", text="Tipo")
        self.tree_respaldos.column("Tipo", width=100, anchor="center")
        self.tree_respaldos.heading("Nombre", text="Nombre del Archivo")
        self.tree_respaldos.column("Nombre", width=250, anchor="center")
        self.tree_respaldos.heading("Tamaño", text="Tamaño")
        self.tree_respaldos.column("Tamaño", width=100, anchor="center")

        self.tree_respaldos.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        self.tree_respaldos.bind("<<TreeviewSelect>>", self._on_respaldo_select)
        self.tree_respaldos.bind("<Button-1>", self._on_respaldo_click)

        acciones_respaldos = ctk.CTkFrame(self.frame_respaldos, fg_color="transparent")
        acciones_respaldos.grid(row=3, column=0, padx=30, pady=20, sticky="ew")
        
        self.btn_crear_respaldo = ctk.CTkButton(acciones_respaldos, text="💾 Crear Ahora", font=("Roboto", 14, "bold"), fg_color="#2980B9", hover_color="#3498DB", command=self._crear_respaldo_manual)
        self.btn_crear_respaldo.pack(side="left", padx=5)

        self.btn_exportar = ctk.CTkButton(acciones_respaldos, text="📤 Exportar Respaldo", state="disabled", font=("Roboto", 14, "bold"), fg_color="#8E44AD", hover_color="#9B59B6", command=self._exportar_respaldo)
        self.btn_exportar.pack(side="left", padx=10)

        self.btn_restaurar = ctk.CTkButton(acciones_respaldos, text="📂 Restaurar", state="disabled", fg_color="#D35400", hover_color="#E67E22", font=("Roboto", 14, "bold"), command=self._confirmar_restaurar)
        self.btn_restaurar.pack(side="right", padx=5)
        
        # --- SECCIÓN DE ACTUALIZACIONES ---
        self.frame_actualizaciones = ctk.CTkFrame(self.frame_respaldos, fg_color="#EBF5FB", corner_radius=10)
        self.frame_actualizaciones.grid(row=4, column=0, padx=30, pady=(0, 20), sticky="ew")
        
        self.lbl_version = ctk.CTkLabel(self.frame_actualizaciones, text=f"Versión actual: {VERSION_ACTUAL}", font=("Roboto", 14, "bold"), text_color="#154360")
        self.lbl_version.pack(side="left", padx=20, pady=15)
        
        self.btn_actualizar = ctk.CTkButton(self.frame_actualizaciones, text="🔄 Buscar Actualizaciones", font=("Roboto", 14, "bold"), fg_color="#F39C12", hover_color="#D68910", command=self._buscar_actualizacion)
        self.btn_actualizar.pack(side="right", padx=20, pady=15)

    # ==========================================
    # LÓGICA DE ACTUALIZADOR
    # ==========================================
    def _buscar_actualizacion(self):
        self.btn_actualizar.configure(state="disabled", text="Buscando en la nube...")
        threading.Thread(target=self._hilo_actualizacion, daemon=True).start()

    def _hilo_actualizacion(self):
        try:
            url_api = f"https://api.github.com/repos/{REPO}/releases/latest"
            respuesta = requests.get(url_api, timeout=5)
            
            if respuesta.status_code != 200:
                self.after(0, lambda: self._terminar_busqueda("⚠️ No se encontró el servidor de actualizaciones."))
                return
                
            datos = respuesta.json()
            version_nube = datos.get("tag_name")
            
            if version_nube and version_nube != VERSION_ACTUAL:
                self.after(0, lambda: self.btn_actualizar.configure(text="Descargando y preparando..."))
                
                if "assets" in datos and len(datos["assets"]) > 0:
                    url_descarga = datos["assets"][0]["browser_download_url"]
                    exe_nuevo = requests.get(url_descarga)
                    
                    with open("app_nueva.exe", "wb") as archivo:
                        archivo.write(exe_nuevo.content)
                        
                    if getattr(sys, 'frozen', False):
                        nombre_exe = os.path.basename(sys.executable)
                    else:
                        nombre_exe = "CuadernoFinanzas.exe" 
                        
                    bat_code = f"""@echo off
timeout /t 2 /nobreak > NUL
del "{nombre_exe}"
ren "app_nueva.exe" "{nombre_exe}"
start "" "{nombre_exe}"
del "%~f0"
"""
                    with open("actualizar.bat", "w") as bat_file:
                        bat_file.write(bat_code)
                        
                    self.after(0, lambda: self._mostrar_notificacion("✅ Actualización lista. Reiniciando...", es_error=False))
                    subprocess.Popen("actualizar.bat", shell=True)
                    self.after(2000, self.destroy)
                else:
                    self.after(0, lambda: self._terminar_busqueda("⚠️ Hay una versión, pero no se subió el archivo ejecutable."))
            else:
                self.after(0, lambda: self._terminar_busqueda("✅ Ya tienes la última versión instalada.", es_error=False))
                
        except Exception as e:
            self.after(0, lambda: self._terminar_busqueda(f"❌ Error al conectar: {str(e)}"))
            
    def _terminar_busqueda(self, mensaje, es_error=True):
        self.btn_actualizar.configure(state="normal", text="🔄 Buscar Actualizaciones")
        self._mostrar_notificacion(mensaje, es_error=es_error)


    # ==========================================
    # LÓGICA DE INTERFAZ Y DATOS
    # ==========================================
    def _mostrar_notificacion(self, mensaje, es_error=True):
        if self.timer_notificacion:
            self.after_cancel(self.timer_notificacion)
        color = "#E74C3C" if es_error else "#27AE60"
        self.lbl_notif.configure(text=mensaje, text_color=color)
        self.timer_notificacion = self.after(4000, lambda: self.lbl_notif.configure(text=""))

    def _actualizar_dashboard(self):
        entradas, salidas, saldo = self.db.obtener_totales()
        self.lbl_total_ingresos.configure(text=f"${entradas:,.2f}")
        self.lbl_total_gastos.configure(text=f"${salidas:,.2f}")
        
        color_saldo = "#154360" if saldo >= 0 else "#C0392B"
        texto_saldo = f"${saldo:,.2f}"
        self.lbl_saldo_actual.configure(text=texto_saldo, text_color=color_saldo)

    def _cargar_historial(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        total_registros = self.db.obtener_total_registros()
        total_paginas = (total_registros + self.registros_por_pagina - 1) // self.registros_por_pagina
        if total_paginas == 0: total_paginas = 1
        if self.pagina_actual > total_paginas: self.pagina_actual = total_paginas

        offset = (self.pagina_actual - 1) * self.registros_por_pagina
        registros = self.db.obtener_historial(self.registros_por_pagina, offset)

        for i, reg in enumerate(registros):
            t_id, fecha, tipo, monto, concepto, saldo = reg
            
            concepto_limpio = concepto.replace("\n", " ") 
            if len(concepto_limpio) > 50:
                concepto_limpio = concepto_limpio[:47] + "..."
            
            if tipo == 'Entrada':
                monto_str = f"+ ${monto:,.2f}"
                tag = f'entrada_{i%2}'
            else:
                monto_str = f"- ${monto:,.2f}"
                tag = f'salida_{i%2}'
                
            saldo_str = f"${saldo:,.2f}"
            fecha_str = fecha.split(' ')[0]

            self.tree.insert("", "end", iid=str(t_id), values=(fecha_str, monto_str, concepto_limpio, saldo_str), tags=(tag,))

        self.tree.tag_configure('entrada_0', foreground='#0E6655', font=("Roboto", 12, "bold"), background='#FDFAF0') 
        self.tree.tag_configure('entrada_1', foreground='#0E6655', font=("Roboto", 12, "bold"), background='#F2EFE4') 
        self.tree.tag_configure('salida_0', foreground='#B03A2E', font=("Roboto", 12, "bold"), background='#FDFAF0')
        self.tree.tag_configure('salida_1', foreground='#B03A2E', font=("Roboto", 12, "bold"), background='#F2EFE4')

        self.lbl_pagina.configure(text=f"Pág {self.pagina_actual}/{total_paginas}")
        self.btn_anterior.configure(state="normal" if self.pagina_actual > 1 else "disabled")
        self.btn_siguiente.configure(state="normal" if self.pagina_actual < total_paginas else "disabled")
        
        self._on_tree_select(None)

    def _on_tree_click(self, event):
        region = self.tree.identify_region(event.x, event.y)
        if region not in ("tree", "cell"):
            for item in self.tree.selection():
                self.tree.selection_remove(item)
            self._on_tree_select(None)

    def _on_tree_select(self, event):
        seleccion = self.tree.selection()
        if seleccion:
            self.btn_restaurar.configure(state="normal")
            self.btn_exportar.configure(state="normal")
            if self.esperando_confirmacion_eliminar:
                self._cancelar_confirmacion_eliminar()
        else:
            self.btn_restaurar.configure(state="disabled")
            self.btn_exportar.configure(state="disabled")

    def _abrir_detalles(self, event):
        seleccion = self.tree.selection()
        if not seleccion: return
        t_id = seleccion[0]
        
        registro = self.db._ejecutar("SELECT fecha_hora, tipo, monto, concepto FROM transacciones WHERE id=?", (t_id,)).fetchone()
        if not registro: return
        
        fecha, tipo, monto, concepto = registro
        
        self.lbl_detalle_fecha.configure(text=f"📅 Fecha del Registro: {fecha}")
        self.lbl_detalle_tipo.configure(text=f"📌 Tipo: {'Ingreso (+)' if tipo == 'Entrada' else 'Gasto (-)'}")
        self.lbl_detalle_monto.configure(text=f"💰 Monto: ${monto:,.2f}", text_color="#117A65" if tipo == 'Entrada' else "#C0392B")
        
        self.txt_detalle_concepto.configure(state="normal")
        self.txt_detalle_concepto.delete("1.0", "end")
        self.txt_detalle_concepto.insert("1.0", concepto)
        self.txt_detalle_concepto.configure(state="disabled")
        
        self._mostrar_pantalla("detalles")

    # ==========================================
    # LÓGICA DE REGISTRO / EDICIÓN
    # ==========================================
    def _format_monto_dinamico(self, event=None):
        texto = self.entry_monto.get().strip()
        if not texto:
            self.lbl_monto_format.configure(text="")
            return
        try:
            num = float(texto.replace(',', '.'))
            if num > 999999999:
                self.lbl_monto_format.configure(text="Límite excedido", text_color="#E74C3C")
            else:
                if num.is_integer():
                    formateado = f"{int(num):,}".replace(',', '.')
                else:
                    formateado = f"{num:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')
                self.lbl_monto_format.configure(text=f"= ${formateado}", text_color="#27AE60")
        except ValueError:
            self.lbl_monto_format.configure(text="Solo números", text_color="#E74C3C")

    def _preparar_nuevo_registro(self):
        self.modo_edicion = False
        self.id_edicion = None
        self.lbl_titulo_registro.configure(text="Nuevo Apunte")
        self.lbl_fecha_edicion.configure(text="")
        self.entry_monto.delete(0, 'end')
        self.entry_concepto.delete("1.0", 'end')
        self.seg_tipo.set("Gasto (-)")
        self._format_monto_dinamico()
        self._mostrar_pantalla("registro")

    def _preparar_edicion(self):
        seleccion = self.tree.selection()
        if not seleccion: return
        self.id_edicion = seleccion[0]
        
        registro = self.db._ejecutar("SELECT fecha_hora, tipo, monto, concepto FROM transacciones WHERE id=?", (self.id_edicion,)).fetchone()
        if not registro: return
        fecha, tipo, monto, concepto = registro
        
        self.modo_edicion = True
        self.lbl_titulo_registro.configure(text="Editar Apunte")
        self.lbl_fecha_edicion.configure(text=f"Editando apunte del: {fecha}")
        
        self.entry_monto.delete(0, 'end')
        self.entry_monto.insert(0, str(monto))
        self.entry_concepto.delete("1.0", 'end')
        self.entry_concepto.insert("1.0", concepto)
        self.seg_tipo.set("Ingreso (+)" if tipo == 'Entrada' else "Gasto (-)")
        
        self._format_monto_dinamico()
        self._mostrar_pantalla("registro")

    def _procesar_formulario(self):
        str_monto = self.entry_monto.get().strip()
        concepto = self.entry_concepto.get("1.0", "end-1c").strip()
        tipo_str = self.seg_tipo.get()
        tipo = 'Entrada' if "Ingreso" in tipo_str else 'Salida'

        if not str_monto or not concepto:
            self._mostrar_notificacion("⚠️ Todos los campos son obligatorios.")
            return

        try:
            monto = float(str_monto.replace(',', '.'))
        except ValueError:
            self._mostrar_notificacion("⚠️ El monto debe ser numérico.")
            return
            
        if monto <= 0:
            self._mostrar_notificacion("⚠️ El monto debe ser mayor a cero.")
            return
        if monto > 999999999:
            self._mostrar_notificacion("⚠️ El monto excede el límite permitido (999.999.999).")
            return

        try:
            if self.modo_edicion:
                self.db.actualizar_transaccion(self.id_edicion, tipo, monto, concepto)
                self._mostrar_notificacion("✅ Apunte actualizado.", es_error=False)
            else:
                self.db.registrar_transaccion(tipo, monto, concepto)
                self._mostrar_notificacion("✅ Apunte guardado.", es_error=False)
            
            self._mostrar_pantalla("principal")
        except Exception as e:
            self._mostrar_notificacion(f"Error interno: {str(e)}")

    def _confirmar_eliminar(self):
        seleccion = self.tree.selection()
        if not seleccion: return
        
        if not self.esperando_confirmacion_eliminar:
            self.esperando_confirmacion_eliminar = True
            self.btn_eliminar.configure(text="⚠️ ¿Seguro?", fg_color="#C0392B")
            self.timer_eliminar = self.after(3000, self._cancelar_confirmacion_eliminar)
        else:
            self.after_cancel(self.timer_eliminar)
            self.esperando_confirmacion_eliminar = False
            t_id = seleccion[0]
            try:
                self.db.eliminar_transaccion(t_id)
                self._cancelar_confirmacion_eliminar()
                self._actualizar_dashboard()
                self._cargar_historial()
                self._mostrar_notificacion("🗑️ Apunte borrado.", es_error=False)
            except Exception as e:
                self._mostrar_notificacion(f"Error al eliminar: {str(e)}")

    def _cancelar_confirmacion_eliminar(self):
        self.esperando_confirmacion_eliminar = False
        self.btn_eliminar.configure(text="🗑️ Borrar", fg_color="#E74C3C")

    # ==========================================
    # RESPALDOS LOGIC
    # ==========================================
    def _cargar_lista_respaldos(self):
        for item in self.tree_respaldos.get_children():
            self.tree_respaldos.delete(item)
            
        if not os.path.exists(self.db.respaldos_dir): return
            
        archivos = glob.glob(os.path.join(self.db.respaldos_dir, "*.db"))
        archivos.sort(key=os.path.getmtime, reverse=True)
        
        for arch in archivos:
            nombre = os.path.basename(arch)
            tamano = f"{os.path.getsize(arch) / 1024:.1f} KB"
            fecha = datetime.fromtimestamp(os.path.getmtime(arch)).strftime('%Y-%m-%d %H:%M')
            tipo = "Automático" if "auto" in nombre else "Manual"
            self.tree_respaldos.insert("", "end", iid=arch, values=(fecha, tipo, nombre, tamano))
            
        self._on_respaldo_select(None)

    def _crear_respaldo_manual(self):
        if not os.path.exists(self.db.respaldos_dir): os.makedirs(self.db.respaldos_dir)
        nombre = os.path.join(self.db.respaldos_dir, f"finanzas_manual_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db")
        try:
            shutil.copy2(self.db.db_name, nombre)
            self._cargar_lista_respaldos()
            self._mostrar_notificacion("✅ Respaldo manual creado.", es_error=False)
        except Exception as e:
            self._mostrar_notificacion(f"❌ Error: {e}")

    def _on_respaldo_click(self, event):
        region = self.tree_respaldos.identify_region(event.x, event.y)
        if region not in ("tree", "cell"):
            for item in self.tree_respaldos.selection():
                self.tree_respaldos.selection_remove(item)
            self._on_respaldo_select(None)

    def _on_respaldo_select(self, event):
        seleccion = self.tree_respaldos.selection()
        if seleccion:
            self.btn_restaurar.configure(state="normal")
            self.btn_exportar.configure(state="normal")
            if self.esperando_confirmacion_restaurar:
                self._cancelar_confirmacion_restaurar()
        else:
            self.btn_restaurar.configure(state="disabled")
            self.btn_exportar.configure(state="disabled")

    def _exportar_respaldo(self):
        seleccion = self.tree_respaldos.selection()
        if not seleccion: return
        archivo_origen = seleccion[0]
        nombre_sugerido = os.path.basename(archivo_origen)
        
        ruta_destino = filedialog.asksaveasfilename(
            defaultextension=".db",
            initialfile=nombre_sugerido,
            title="Exportar Respaldo a...",
            filetypes=[("SQLite Database", "*.db"), ("Todos los archivos", "*.*")]
        )
        
        if ruta_destino:
            try:
                shutil.copy2(archivo_origen, ruta_destino)
                self._mostrar_notificacion("✅ Respaldo exportado exitosamente.", es_error=False)
            except Exception as e:
                self._mostrar_notificacion(f"❌ Error al exportar: {e}")

    def _confirmar_restaurar(self):
        seleccion = self.tree_respaldos.selection()
        if not seleccion: return
        
        if not self.esperando_confirmacion_restaurar:
            self.esperando_confirmacion_restaurar = True
            self.btn_restaurar.configure(text="⚠️ ¿Seguro?", fg_color="#C0392B")
            self.timer_restaurar = self.after(3500, self._cancelar_confirmacion_restaurar)
        else:
            self.after_cancel(self.timer_restaurar)
            self.esperando_confirmacion_restaurar = False
            self.btn_restaurar.configure(text="📂 Restaurar", fg_color="#D35400")
            try:
                shutil.copy2(seleccion[0], self.db.db_name)
                self._mostrar_pantalla("principal")
                self._mostrar_notificacion("🔄 Base de datos restaurada.", es_error=False)
            except Exception as e:
                self._mostrar_notificacion(f"❌ Error: {e}")

    def _cancelar_confirmacion_restaurar(self):
        self.esperando_confirmacion_restaurar = False
        self.btn_restaurar.configure(text="📂 Restaurar", fg_color="#D35400")

    # ==========================================
    # PAGINACIÓN
    # ==========================================
    def _pagina_anterior(self):
        if self.pagina_actual > 1:
            self.pagina_actual -= 1
            self._cargar_historial()

    def _pagina_siguiente(self):
        total_paginas = (self.db.obtener_total_registros() + self.registros_por_pagina - 1) // self.registros_por_pagina
        if self.pagina_actual < total_paginas:
            self.pagina_actual += 1
            self._cargar_historial()

if __name__ == "__main__":
    app = AppFinanzas()
    app.mainloop()
