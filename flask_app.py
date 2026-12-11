print(">>> 1. EL ARCHIVO SI SE EJECUTA")
import os
import re
import logging
import requests
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from flask_babel import Babel, gettext, _
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
from datetime import timedelta
import uuid
from decimal import Decimal, InvalidOperation
import psycopg2
from psycopg2.extras import RealDictCursor
from logica import registrar_producto, procesar_venta_logica, get_conn, analizar_ventas, rellenar_stock, obtener_productos_para_rellenar, init_db, crear_tienda_logica_completa, obtener_mi_tienda, registrar_producto_con_categoria_auto, obtener_productos_agrupados_automatico, obtener_tienda_publica_por_slug

print(">>> 2. IMPORTS LISTOS")
app = Flask(__name__)
app.secret_key = 'bialink_clave_secreta_123'
app.permanent_session_lifetime = timedelta(days=30)
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024

@app.route('/robots.txt')
def robots_txt():
    contenido = "User-agent: *\nAllow: /\n"

    return app.response_class(
        contenido,
        status=200,
        mimetype='text/plain',
        headers={
            "Cache-Control": "public, max-age=0, must-revalidate"
        }
    )       

app.config['BABEL_DEFAULT_LOCALE'] = 'es'
app.config['BABEL_SUPPORTED_LOCALES'] = ['es', 'en']

babel = Babel()

BIA_CORE_URL = os.getenv("BIA_CORE_URL")
BIA_LINK_API_TOKEN = os.getenv("BIA_LINK_API_TOKEN")

def notificar_bia_core(usuario_id):
    if not BIA_CORE_URL or not BIA_LINK_API_TOKEN:
        logging.warning("BIA CORE no está configurado todavía.")
        return False

    try:
        respuesta = requests.post(
            f"{BIA_CORE_URL.rstrip('/')}/api/core/negocio",
            json={"usuario_id": int(usuario_id)},
            headers={"X-BIA-TOKEN": BIA_LINK_API_TOKEN},
            timeout=15
        )

        respuesta.raise_for_status()
        resultado = respuesta.json()

        if resultado.get("ok"):
            logging.info("BIA CORE recibió los datos del negocio.")
            return True

        logging.warning("BIA CORE no pudo recibir los datos.")
        return False

    except requests.RequestException as e:
        logging.error("Error de conexión con BIA CORE: %s", e)
        return False
    except (ValueError, TypeError):
        logging.error("Respuesta inválida de BIA CORE.")
        return False

def get_locale():
  print(">>> NAVEGADOR MANDA:", request.accept_languages)
  idioma = request.accept_languages.best_match(['es', 'en'])
  print(">>> BABEL ESCOGIÓ:", idioma)
  return idioma

babel.init_app(app, locale_selector=get_locale)
print(">>> 3. BABEL INICIALIZADO")

ADMIN_ID = os.getenv("ADMIN_ID")

@app.context_processor
def inject_tester():
    uid = session.get('user_id')
    return dict(es_tester=bool(uid and ADMIN_ID and str(uid) == str(ADMIN_ID)))

init_db()

@app.route('/')
def inicio():
    if 'user_id' in session:
        return redirect(url_for('registrar'))
    return redirect(url_for('registro'))

def login_requerido(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if 'user_id' not in session:
            
            if request.path.startswith('/api/'):
                return jsonify({
                    "hay_ventas": False,
                    "mensaje": "Inicia sesión para continuar",
                    "total_dia": 0.0,
                    "productos": {},
                    "estado_dia": "error",
                    "sugerencias": [],
                    "error": "No autenticado"
                }), 401
        
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return wrapper
                            
def obtener_productos(usuario_id):
    conn = get_conn()
    cursor = conn.cursor(cursor_factory=RealDictCursor) 
    try:
        cursor.execute(' SELECT "identificación", nombre, precio, costo, cantidad FROM productos WHERE usuario_id=%s AND cantidad > 0', (usuario_id,)) 
        productos = cursor.fetchall()
        return True, "Productos cargados", productos 
    except:
        return False, "Error al cargar productos", []
    finally:
        cursor.close()
        conn.close()

def obtener_producto_por_id(producto_id, usuario_id):
    conn = get_conn()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute("""
            SELECT identificación, nombre, precio, costo, cantidad 
            FROM productos 
            WHERE identificación = %s AND usuario_id = %s
        """, (producto_id, usuario_id))
        producto = cursor.fetchone()
        
        if not producto:
            return False, "Producto no encontrado", None
            
        return True, "Producto encontrado", producto
        
    except Exception as e:
        print("Error obtener_producto_por_id:", str(e))
        return False, "Error al buscar producto", None
    finally:
        cursor.close()
        conn.close()


@app.route('/registrar', methods=['GET', 'POST'])
def registrar():
    if request.method == 'POST':
        try:
            nombre = request.form['nombre'].strip()
            precio = float(request.form['precio'])
            costo = float(request.form['costo'])
            cantidad = int(request.form['cantidad'])
        except ValueError:
            flash("❌ Precio, costo y cantidad deben ser números válidos", "error")
            return render_template('registrar.html', active_page='registrar')

        if not nombre:
            flash("❌ El nombre del producto no puede estar vacío", "error")
            return render_template('registrar.html', active_page='registrar')

        if len(nombre) > 50:
            flash("❌ El nombre no puede tener más de 50 caracteres", "error")
            return render_template('registrar.html', active_page='registrar')

        if precio <= 0:
            flash("❌ El precio debe ser mayor a 0", "error")
            return render_template('registrar.html', active_page='registrar')

        if costo < 0:
            flash("❌ El costo de producción no puede ser negativo", "error")
            return render_template('registrar.html', active_page='registrar')

        if costo > precio:
            flash("❌ El costo de producción no puede ser mayor al precio de venta", "error")
            return render_template('registrar.html', active_page='registrar')

        if cantidad <= 0:
            flash("❌ La cantidad debe ser mayor a 0", "error")
            return render_template('registrar.html', active_page='registrar')
      
              
        if 'user_id' not in session:
            return redirect(url_for('login'))  
    
        usuario_id = session['user_id']
      
        print("TIPO USUARIO:", type(usuario_id).__name__)
        print("VALOR USUARIO:", repr(usuario_id))
        exito, msg = registrar_producto_con_categoria_auto(
          usuario_id,
          nombre,
          precio,
          costo,
          cantidad
        )            
        if exito:
            return redirect(url_for('exito'))
        else:
            flash(msg, "error")

    return render_template('registrar.html', active_page='registrar')

@app.route('/exito')
def exito():
       return render_template('exito.html', active_page='registrar')

@app.route('/exito_cuenta')
def exito_cuenta():
    return render_template('exito_cuenta.html', active_page='auth')

@app.route('/dashboard')
@login_requerido
def dashboard():
    usuario_id = session['user_id']
    exito, mensaje, productos = obtener_productos(usuario_id)
    return render_template('dashboard.html', productos=productos, active_page='dashboard')

@app.route('/procesar_venta', methods=['POST'])
@login_requerido
def procesar_venta():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    usuario_id = session['user_id']
    producto_id = request.form.get('producto_id', type=int)
    cantidad_vendida = request.form.get('cantidad', type=int)

    if not producto_id or not cantidad_vendida or cantidad_vendida <= 0:
        flash("❌ Selecciona un producto y cantidad válida", "error")
        return redirect(url_for('registrar_venta'))

    exito, mensaje = procesar_venta_logica(producto_id, cantidad_vendida, usuario_id)

    if exito:
        return render_template('venta_exito.html') 
    else:
        flash(mensaje, "error")
        return redirect(url_for('registrar_venta'))
                   
@app.route('/venta', methods=['GET', 'POST'])
@login_requerido
def registrar_venta():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    usuario_id = session['user_id']
    
    if request.method == 'POST':
        
        print("=== DATOS DEL FORM ===", request.form)
        
        producto_id = request.form.get('producto_id')
        cantidad = request.form.get('cantidad')
        
        print(f"Producto: {producto_id}, Cantidad: {cantidad}")
        
        if not all([producto_id, cantidad]):
            return "Faltan campos del formulario", 400
        
        producto_id = int(producto_id)
        cantidad = int(cantidad)
        
        exito, mensaje, producto = obtener_producto_por_id(producto_id, usuario_id)
        
        if not exito:
            flash(mensaje, 'error')
            return redirect(url_for('registrar_venta'))
        
        if producto['cantidad'] < cantidad:
            flash(f'Solo tienes {producto["cantidad"]} en stock', 'error')
            return redirect(url_for('registrar_venta'))
        
        precio = float(producto['precio'])
        costo = float(producto['costo'])
        total = precio * cantidad
        
        print(f"Venta OK: {producto['nombre']} x{cantidad} = ${total}")
        
        ganancia = (precio - costo) * cantidad
        
        conn = get_conn()
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT INTO ventas (usuario_id, producto_id, cantidad, precio_unitario, costo_unitario, total, ganancia, fecha)
                VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
            """, (usuario_id, producto_id, cantidad, precio, costo, total, ganancia))
            
            cursor.execute("""
                UPDATE productos SET cantidad = cantidad - %s
                WHERE "identificación" = %s AND usuario_id = %s
            """, (cantidad, producto_id, usuario_id))
            
            conn.commit()
            
            flash(f'Venta registrada: {producto["nombre"]} x {cantidad} = ${total}','success')
            return render_template('venta_exito.html')
            
        except Exception as e:
            conn.rollback()
            flash(f'Error al guardar: {str(e)}', 'error')
            print('=== ERROR EN POST ===', str(e))
            return redirect(url_for('registrar_venta'))

        finally:
           cursor.close()
           conn.close()

    return render_template('registrar_venta.html')
           
@app.route('/api/productos')
@login_requerido
def api_productos():
    if 'user_id' not in session:
        return jsonify([])

    try:
        conn = get_conn()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        cursor.execute('''
            SELECT "identificación", nombre, precio, costo, cantidad 
            FROM productos 
            WHERE usuario_id = %s AND cantidad > 0
        ''', (session['user_id'],))
        
        productos = cursor.fetchall()
        cursor.close()
        conn.close()

        lista = []
        for p in productos:
            lista.append({
                'id': p['identificación'],
                'nombre': p['nombre'],
                'precio': float(p['precio'] or 0),
                'costo': float(p['costo'] or 0),
                'cantidad': p['cantidad'] or 0
            })
        return jsonify(lista)
        
    except Exception as e:
        return jsonify({'error': True, 'mensaje': str(e)}), 500

@app.route('/api/debug/tabla')
@login_requerido
def debug_tabla():
    try:
        conn = get_conn()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("""
            SELECT column_name, data_type 
            FROM information_schema.columns 
            WHERE table_name = 'productos'
            ORDER BY ordinal_position
        """)
        columnas = cursor.fetchall()
        cursor.close()
        conn.close()
        return jsonify(columnas)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/registro',methods=['GET','POST'])
def registro():
    if 'user_id' in session:
        return redirect(url_for('registrar'))

    if request.method == 'POST':
        correo = request.form['correo']
        password = request.form['password']
        password_confirm = request.form['confirmar']
        nombre = correo.split('@')[0]

        if password!= password_confirm:
            flash("❌ Las contraseñas no coinciden", "error")
            return render_template('auth.html')

        hash_pass = generate_password_hash(password)
        conn = get_conn()
        cursor = conn.cursor()

        try:
            cursor.execute("INSERT INTO usuarios (nombre, correo, password) VALUES (%s,%s,%s)", (nombre, correo, hash_pass))
            conn.commit()
            
            cursor.execute("SELECT id FROM usuarios WHERE correo=%s", (correo,))
            nuevo_user = cursor.fetchone()
            session.permanent = True
            session['user_id'] = nuevo_user[0]
            notificar_bia_core(session['user_id'])
            
            flash("✅ Usuario registrado. Ya puedes iniciar sesión", "success")
            return redirect(url_for('exito_cuenta'))
        except Exception as e:
            flash("❌ Ese correo ya existe", "error")
            print("ERROR BD:", e)
            flash(f"❌ Error: {e}","error")
        finally:
            cursor.close()
            conn.close()

    return render_template('auth.html')
            
@app.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        return redirect(url_for('registrar'))

    if request.method == 'POST':
        correo = request.form['correo']
        password = request.form['password']
        conn = get_conn()
        cursor = conn.cursor()
        cursor.execute("SELECT id, password FROM usuarios WHERE correo=%s", (correo,))
        user = cursor.fetchone()
        cursor.close()
        conn.close()
        if user and check_password_hash(user[1], password):
            session.permanent = True
            session['user_id'] = user[0]
            notificar_bia_core(session['user_id'])
            return redirect(url_for('login_exito')) 
        else:
            flash("❌ Correo o contraseña incorrecta", "error")
    return render_template('login.html')

@app.route('/login_exito')
@login_requerido
def login_exito():
    return render_template('login_exito.html')
            
@app.route('/logout')
@login_requerido
def logout():
    session.pop('user_id', None)
    return redirect(url_for('login'))

@app.route('/api/analisis-ventas')
@login_requerido
def api_analisis_ventas():
    try:
        print(">>>ENTRE A LA API")
        usuario_id = session['user_id']
        tz = request.args.get('tz', 'America/Mexico_City')

        print(f"[DEBUG] usuario_id: {usuario_id}, tz: {tz}")
        
        hay_ventas, productos, total_dia = analizar_ventas(usuario_id, get_conn, tz)

        print(f"[DEBUG] Resultado: hay_ventas={hay_ventas}, total={total_dia}")

        if not hay_ventas:
            return jsonify({
                "hay_ventas": False,
                "mensaje": "No hay ventas registradas hoy",
                "total_dia": 0.0,
                "productos": {},
                "estado_dia": "sin_ventas",
                "sugerencias": ["Registra tu primera venta del día"]
            })

        productos_json = {}
        sugerencias = []

        for nombre, datos in productos.items():
            ganancia_neta = float(datos['ganancia_neta'])
            productos_json[nombre] = {
                "unidades": int(datos['unidades']),
                "ganancia_bruta": float(datos['ganancia_bruta']),
                "ganancia_neta": ganancia_neta,
                "rendimiento": datos['rendimiento']
            }
            if ganancia_neta < 300:
                sugerencias.append(f"Haz promoción en {nombre}")

        total_dia = float(total_dia)
        if total_dia >= 2000:
            estado = "excelente"
        elif total_dia >= 1000:
            estado = "bueno"
        else:
            estado = "bajo"

        return jsonify({
            "hay_ventas": True,
            "mensaje": "Ventas del día cargadas",
            "total_dia": total_dia,
            "productos": productos_json,
            "estado_dia": estado,
            "sugerencias": sugerencias
        })

    except Exception as e:
        print("❌ Error en /api/analisis-ventas:", e)
        return jsonify({
            "hay_ventas": False,
            "mensaje": "Error al cargar datos",
            "total_dia": 0.0,
            "productos": {},
            "estado_dia": "error",
            "sugerencias": [],
            "error": str(e)
        }), 500

@app.route('/analizar-ventas')  
@login_requerido
def pagina_analizar_ventas():
    return render_template('analizar_ventas.html')

@app.route('/rellenar_stock', methods=['GET', 'POST'])
def rellenar_stock_route():
    if 'user_id' not in session:
        return redirect(url_for('login'))

    usuario_id = session['user_id']

    if request.method == 'POST':
        opcion = request.form.get('opcion')
        cantidad_agregar = request.form.get('cantidad_agregar', type=int)

        if cantidad_agregar is None or cantidad_agregar <= 0:
            flash('❌ Cantidad inválida', 'error')
            return redirect(url_for('rellenar_stock_route'))

        if not opcion:
            flash('❌ Selecciona un producto', 'error')
            return redirect(url_for('rellenar_stock_route'))

        success, mensaje, nombre_producto = rellenar_stock(get_conn, usuario_id, opcion, cantidad_agregar)
        if success:
            return redirect(url_for('stock_actualizado', producto=nombre_producto, agregado=cantidad_agregar))
        else:
          flash(mensaje, 'error')
          return redirect(url_for('rellenar_stock_route'))

    productos = obtener_productos_para_rellenar(get_conn, usuario_id)
    return render_template('rellenar_stock.html', productos=productos)

@app.route('/stock_actualizado')
def stock_actualizado():
    return render_template('stock_actualizado.html')

@app.route('/salir')
def salir():
    return render_template('salir.html')

if __name__ == '__main__':
    print(">>> 4. ENTRE AL MAIN")
    app.run(debug=True, host='0.0.0.0', port=5000, use_reloader=False)

ADMIN_ID = os.getenv("ADMIN_ID")

@app.context_processor
def inject_tester():
    uid = session.get('user_id')
    return dict(es_tester=bool(uid and ADMIN_ID and str(uid) == str(ADMIN_ID)))

@app.route('/crear-tienda', methods=['GET','POST'])
def crear_tienda():
    usuario_id = session.get('user_id')
    if not usuario_id:
        return redirect(url_for('login'))

    tienda = obtener_mi_tienda(usuario_id) 
    if tienda.get('existe'):
        return redirect(f"/{tienda['slug']}") 

    if request.method == 'POST':
        nombre = request.form.get('nombre_tienda','').strip()
        slug_raw = request.form.get('slug_tienda','').strip().lower()
        slug = re.sub(r'[^a-z0-9-]', '', slug_raw.replace(' ', '-')) 
        
        if not slug:
            flash('El identificador no es válido', 'error')
            return render_template('crear_tienda.html', tienda=tienda)

        if slug and obtener_tienda_publica_por_slug(slug).get('found'):
            flash('Ese link ya está ocupado, elige otro', 'error')
            return render_template('crear_tienda.html', tienda=tienda)

        color = request.form.get('color_principal','#2563eb')
        logo = request.files.get('logo')
        descripcion = request.form.get('descripcion','')
        whatsapp = request.form.get('whatsapp','')
        banner = request.files.get('banner')

        ok, msg = crear_tienda_logica_completa(usuario_id, nombre, slug, descripcion, whatsapp, logo, banner, color)
        flash(msg, 'success' if ok else 'error')
        if ok:
            return redirect(f"/{slug}") 

    return render_template('crear_tienda.html', tienda=tienda)

@app.route('/t/<slug>')
@app.route('/<slug>') # para que /bia-link y /t/bia-link funcionen los dos
def tienda_publica(slug):

    if '.' in slug or slug in ['login','register','dashboard','crear-tienda','agregar-producto','logout','static','favicon.ico']:
        from flask import abort
        abort(404)
      
    data = obtener_tienda_publica_por_slug(slug)

    if not data:
        return render_template('404.html'), 404
      
    found = data.get('found')

    if found is None:
        return "Error temporal, intenta de nuevo", 500
    if not found:
        return render_template('404.html'), 404

        # data viene como {'tienda': {...}, 'productos': [...]}
    tienda = data.get('tienda', {}) or {}
    productos = data.get('productos', []) or []

    if not isinstance(productos, list):
        productos = []

    if productos and len(productos) > 0 and isinstance(productos[0], (list, tuple)):
        productos = [{'nombre': r[0], 'precio': r[1], 'categoria': r[2] if len(r) > 2 else 'General'} for r in productos]

    categorias = list(set([p.get('categoria') for p in productos if isinstance(p, dict) and p.get('categoria')]))

    es_dueno = False
    if session.get('user_id'):
        es_dueno = session.get('user_id') == tienda.get('usuario_id')

    return render_template('tienda_publica.html',
        tienda=tienda,
        productos=productos,
        categorias=categorias,
        es_dueno=es_dueno)

@app.route('/agregar-producto', methods=['POST'])
def agregar_producto():
    usuario_id = session.get('user_id')
    if not usuario_id:
        return redirect(url_for('login'))

    imagen = request.files.get('imagen') or request.files.get('imagen_producto')

    ok, msg = registrar_producto_con_categoria_auto(
        usuario_id,
        request.form.get('nombre',''),
        request.form.get('precio',''),
        request.form.get('costo',''),
        request.form.get('cantidad',''),
        request.form.get('categoria',''),
        imagen
    )
    flash(msg, 'success' if ok else 'error')
    
    tienda = obtener_mi_tienda(usuario_id)
    if tienda.get('existe'):
        return redirect(f"/{tienda['slug']}")
    return redirect(url_for('dashboard'))

