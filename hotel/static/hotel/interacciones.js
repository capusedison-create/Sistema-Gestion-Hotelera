(() => {
    const unaNoche = 86400000;

    for (const buscador of document.querySelectorAll("[data-buscador]")) {
        const { entrada, salida } = buscador.elements;
        entrada.addEventListener("change", () => {
            const fecha = Date.parse(entrada.value);
            if (!Number.isFinite(fecha)) return;
            const minimo = new Date(fecha + unaNoche).toISOString().split("T")[0];
            salida.min = minimo;
            if (salida.value && salida.value < minimo) salida.value = "";
        });
    }

    for (const enlace of document.querySelectorAll("[data-enfocar-fecha]")) {
        enlace.addEventListener("click", () => {
            document.querySelector("[data-buscador] input[name='entrada']")?.focus({ preventScroll: true });
        });
    }

    for (const cuenta of document.querySelectorAll(".cuenta")) {
        document.addEventListener("click", (evento) => {
            if (!cuenta.contains(evento.target)) cuenta.open = false;
        });
        cuenta.addEventListener("keydown", (evento) => {
            if (evento.key === "Escape" && cuenta.open) {
                cuenta.open = false;
                cuenta.querySelector("summary").focus();
            }
        });
    }

    const menu = document.querySelector("[data-menu-gestion]");
    const alternarMenu = document.querySelector("[data-alternar-menu]");
    if (menu && alternarMenu) {
        const compacto = matchMedia("(max-width: 840px)");
        const cambiarMenu = (expandido) => {
            menu.hidden = !expandido;
            alternarMenu.setAttribute("aria-expanded", String(expandido));
        };
        const ajustarMenu = () => {
            alternarMenu.hidden = !compacto.matches;
            cambiarMenu(!compacto.matches);
        };
        alternarMenu.addEventListener("click", () => cambiarMenu(menu.hidden));
        compacto.addEventListener("change", ajustarMenu);
        ajustarMenu();
    }

    const capa = document.querySelector("[data-panel-reserva]");
    if (capa && typeof capa.showModal === "function") {
        let control;
        let ficha;
        let origen;
        const destino = capa.querySelector("[data-contenido-panel]");

        for (const detalle of document.querySelectorAll("[data-detalle-reserva]")) {
            const abrir = detalle.querySelector("summary");
            abrir.addEventListener("click", (evento) => {
                evento.preventDefault();
                control = abrir;
                origen = detalle;
                ficha = detalle.querySelector("[data-ficha-reserva]");
                capa.querySelector("h2").textContent = detalle.dataset.detalleReserva;
                destino.append(ficha);
                capa.showModal();
            });
        }

        capa.querySelector("[data-cerrar-panel]").addEventListener("click", () => capa.close());
        capa.addEventListener("close", () => {
            origen.append(ficha);
            control.focus();
        });
    }

    const resumen = document.querySelector("[data-resumen-pago]");
    if (resumen) {
        const compra = resumen.closest("form");
        const moneda = new Intl.NumberFormat("es-EC", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        const actualizar = () => {
            const modalidad = compra.querySelector("input[name='opcion']:checked");
            const importe = modalidad?.value === "total" ? resumen.dataset.total : resumen.dataset.abono;
            resumen.querySelector("strong").textContent = "USD " + moneda.format(Number(importe));
        };
        for (const opcion of compra.querySelectorAll("input[name='opcion']")) {
            opcion.addEventListener("change", actualizar);
        }
        actualizar();
    }

    const codigoInvitado = document.querySelector("[data-codigo-invitado]");
    if (codigoInvitado && navigator.clipboard?.writeText) {
        const boton = codigoInvitado.querySelector("[data-copiar-codigo]");
        const mensaje = codigoInvitado.querySelector("[data-mensaje-copia]");
        boton.hidden = false;
        boton.addEventListener("click", async () => {
            try {
                await navigator.clipboard.writeText(codigoInvitado.querySelector("code").textContent.trim());
                mensaje.textContent = "Código copiado.";
            } catch {
                mensaje.textContent = "Selecciona el código para copiarlo.";
            }
        });
    }

    const envios = new Map();
    document.addEventListener("submit", (evento) => {
        const formulario = evento.target;
        if (evento.defaultPrevented || !formulario.matches("form[data-espera]")) return;
        if (envios.has(formulario)) {
            evento.preventDefault();
            return;
        }

        const boton = evento.submitter;
        const etiqueta = boton?.querySelector("[data-texto-boton]") || boton;
        envios.set(formulario, {
            boton, etiqueta, anterior: etiqueta?.textContent,
        });
        formulario.setAttribute("aria-busy", "true");
        if (boton) {
            // Se conserva el name/value del botón para las acciones de recepción.
            boton.setAttribute("aria-disabled", "true");
            etiqueta.textContent = boton.dataset.espera || formulario.dataset.espera;
        }
    });
    window.addEventListener("pageshow", () => {
        for (const [formulario, envio] of envios) {
            formulario.removeAttribute("aria-busy");
            envio.boton?.removeAttribute("aria-disabled");
            if (envio.etiqueta) envio.etiqueta.textContent = envio.anterior;
        }
        envios.clear();
    });
})();
