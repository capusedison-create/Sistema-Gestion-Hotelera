# Hotel Oliva · Gestión hotelera

Proyecto académico en Django y SQLite. Permite gestionar huéspedes, consultar disponibilidad, registrar reservas y pagos y controlar entradas y salidas.

## Inicio en Windows

En CMD, desde la carpeta que contiene manage.py, ejecutar una línea a la vez.

```cmd
python -m venv entorno
entorno\Scripts\activate
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py check
python manage.py test hotel -v 2
python manage.py runserver
```

Abrir http://127.0.0.1:8000/ y mantener la terminal abierta. Para detener el servidor usar Ctrl+C.

## Datos de demostración

La base se crea con las migraciones y no contiene las cuentas ni las habitaciones del equipo. Para administrar datos de ejemplo, ejecutar `python manage.py createsuperuser`, iniciar el servidor y entrar en http://127.0.0.1:8000/admin/. Crear primero los tipos de habitación y después las habitaciones. Usar datos ficticios.

## Pruebas

Django crea una base temporal para las 33 pruebas. Para revisar solamente la disponibilidad, ejecutar `python manage.py test hotel.test_disponibilidad -v 2`. Los demás módulos cubren acceso, operaciones y reservas conjuntas.

## Configuración local

Solo para desarrollo. La clave temporal cambia al reiniciar el proceso y puede invalidar sesiones. Para conservarlas, definir DJANGO_SECRET_KEY en el entorno local con un valor privado estable. Mantener las claves, las bases de datos y los entornos virtuales fuera del repositorio.
