
from flask import Flask, render_template, request, redirect, session, send_file, flash, url_for
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import func, or_
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import date, datetime, timedelta
from io import BytesIO
import os
import pandas as pd

app = Flask(__name__)
app.secret_key = "hamburgo_irpf_v7"

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "ir.db")
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + DB_PATH
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024

db = SQLAlchemy(app)

STATUS_DECLARACAO = [
    "Solicitação recebida",
    "Documentos pendentes",
    "Em andamento",
    "Finalizada",
    "Entregue ao cliente",
]
RESULTADOS = ["Sem saldo", "A pagar", "A restituir"]

class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    nome = db.Column(db.String(120), nullable=False, default="Administrador")
    perfil = db.Column(db.String(30), nullable=False, default="admin")
    ativo = db.Column(db.Boolean, default=True)

class Cliente(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(200), nullable=False)
    cpf = db.Column(db.String(20), nullable=False, unique=True)
    telefone = db.Column(db.String(30))
    email = db.Column(db.String(200))
    possui_procuracao = db.Column(db.Boolean, default=False)
    validade_procuracao = db.Column(db.Date)
    observacoes = db.Column(db.Text)
    possui_gov = db.Column(db.Boolean, default=False)
    acesso_gov_validado = db.Column(db.Boolean, default=False)
    obs_acesso_gov = db.Column(db.Text)

class Declaracao(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    cliente_id = db.Column(db.Integer, db.ForeignKey("cliente.id"), nullable=False)
    ano_exercicio = db.Column(db.Integer, nullable=False)
    data_solicitacao = db.Column(db.Date, default=date.today)
    status = db.Column(db.String(60), nullable=False, default="Solicitação recebida")
    responsavel = db.Column(db.String(120))
    checklist_documentos = db.Column(db.Text)
    obs_internas = db.Column(db.Text)
    valor_cobrado = db.Column(db.Float, default=0)
    valor_pago = db.Column(db.Float, default=0)
    forma_pagamento = db.Column(db.String(50))
    data_pagamento = db.Column(db.Date)
    obs_financeiras = db.Column(db.Text)
    resultado = db.Column(db.String(30), default="Sem saldo")
    valor_imposto_pagar = db.Column(db.Float, default=0)
    valor_restituicao = db.Column(db.Float, default=0)
    qtd_parcelas_imposto = db.Column(db.Integer, default=0)

    cliente = db.relationship("Cliente", backref="declaracoes")

    @property
    def valor_pendente(self):
        return round((self.valor_cobrado or 0) - (self.valor_pago or 0), 2)

    @property
    def status_pagamento(self):
        if (self.valor_pago or 0) <= 0:
            return "Não pago"
        if (self.valor_pago or 0) < (self.valor_cobrado or 0):
            return "Parcial"
        return "Pago"

class Parcela(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    declaracao_id = db.Column(db.Integer, db.ForeignKey("declaracao.id"), nullable=False)
    numero = db.Column(db.Integer, nullable=False)
    total_parcelas = db.Column(db.Integer, nullable=False)
    valor = db.Column(db.Float, nullable=False)
    data_vencimento = db.Column(db.Date, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="Pendente")
    data_pagamento = db.Column(db.Date)
    observacao = db.Column(db.Text)

    declaracao = db.relationship("Declaracao", backref="parcelas")

def current_user():
    email = session.get("user")
    if not email:
        return None
    return User.query.filter_by(email=email).first()

@app.context_processor
def inject_globals():
    return {"current_user": current_user(), "today": date.today()}

def require_login():
    if "user" not in session:
        return redirect(url_for("login"))

def require_admin():
    u = current_user()
    if not u or u.perfil != "admin":
        flash("Acesso restrito ao administrador.")
        return redirect(url_for("dashboard"))

def parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None

def to_bool(v):
    return str(v).strip().lower() in {"1","sim","true","x","yes"}

def gerar_parcelas(declaracao, recriar=False):
    if recriar:
        Parcela.query.filter_by(declaracao_id=declaracao.id).delete()
        db.session.commit()
    if declaracao.valor_imposto_pagar and declaracao.qtd_parcelas_imposto and declaracao.qtd_parcelas_imposto > 0:
        if declaracao.parcelas:
            return
        valor_parcela = round(declaracao.valor_imposto_pagar / declaracao.qtd_parcelas_imposto, 2)
        base = date.today().replace(day=min(date.today().day, 28))
        for i in range(1, declaracao.qtd_parcelas_imposto + 1):
            venc = base + timedelta(days=30 * i)
            db.session.add(Parcela(
                declaracao_id=declaracao.id,
                numero=i,
                total_parcelas=declaracao.qtd_parcelas_imposto,
                valor=valor_parcela,
                data_vencimento=venc,
                status="Pendente",
            ))
        db.session.commit()

@app.route("/")
def login():
    if session.get("user"):
        return redirect(url_for("dashboard"))
    return render_template("login.html")

@app.route("/login", methods=["POST"])
def do_login():
    user = User.query.filter_by(email=request.form["email"].strip()).first()
    senha = request.form["senha"]
    if user and user.ativo and check_password_hash(user.password_hash, senha):
        session["user"] = user.email
        return redirect(url_for("dashboard"))
    flash("Login inválido.")
    return redirect(url_for("login"))

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
def dashboard():
    guard = require_login()
    if guard:
        return guard

    ano = request.args.get("ano", "").strip()
    declaracoes_query = Declaracao.query
    if ano:
        try:
            declaracoes_query = declaracoes_query.filter(Declaracao.ano_exercicio == int(ano))
        except ValueError:
            pass

    declaracoes_all = declaracoes_query.all()
    total_clientes = Cliente.query.count()
    total_declaracoes = len(declaracoes_all)
    em_andamento = sum(1 for d in declaracoes_all if d.status in ["Solicitação recebida", "Documentos pendentes", "Em andamento"])
    finalizadas = sum(1 for d in declaracoes_all if d.status in ["Finalizada", "Entregue ao cliente"])
    total_cobrado = round(sum((d.valor_cobrado or 0) for d in declaracoes_all), 2)
    total_pago = round(sum((d.valor_pago or 0) for d in declaracoes_all), 2)
    total_pendente = round(total_cobrado - total_pago, 2)
    total_imposto = round(sum((d.valor_imposto_pagar or 0) for d in declaracoes_all), 2)
    total_restituicao = round(sum((d.valor_restituicao or 0) for d in declaracoes_all), 2)

    status_map = {s: 0 for s in STATUS_DECLARACAO}
    for d in declaracoes_all:
        status_map[d.status] = status_map.get(d.status, 0) + 1

    financeiro = {"Recebido": total_pago, "Pendente": total_pendente, "IR a pagar": total_imposto, "Restituição": total_restituicao}

    resp_map = {}
    for d in declaracoes_all:
        k = d.responsavel or "Sem responsável"
        resp_map[k] = resp_map.get(k, 0) + 1

    hoje = date.today()
    alertas_proc = Cliente.query.filter(
        Cliente.possui_procuracao.is_(True),
        Cliente.validade_procuracao.isnot(None),
        Cliente.validade_procuracao <= hoje + timedelta(days=30)
    ).count()
    alertas_parc = Parcela.query.filter(
        Parcela.status == "Pendente",
        Parcela.data_vencimento <= hoje + timedelta(days=7)
    ).count()

    ultimas = declaracoes_query.order_by(Declaracao.id.desc()).limit(8).all()
    anos_disponiveis = [a[0] for a in db.session.query(Declaracao.ano_exercicio).distinct().order_by(Declaracao.ano_exercicio.desc()).all()]

    return render_template("dashboard.html",
        total_clientes=total_clientes,
        total_declaracoes=total_declaracoes,
        em_andamento=em_andamento,
        finalizadas=finalizadas,
        total_cobrado=total_cobrado,
        total_pago=total_pago,
        total_pendente=total_pendente,
        total_imposto=total_imposto,
        total_restituicao=total_restituicao,
        status_labels=list(status_map.keys()),
        status_values=list(status_map.values()),
        financeiro_labels=list(financeiro.keys()),
        financeiro_values=list(financeiro.values()),
        responsavel_labels=list(resp_map.keys()),
        responsavel_values=list(resp_map.values()),
        alertas_proc=alertas_proc,
        alertas_parc=alertas_parc,
        ultimas=ultimas,
        ano=ano,
        anos_disponiveis=anos_disponiveis,
    )

@app.route("/dashboard/operacional")
def dashboard_operacional():
    guard = require_login()
    if guard:
        return guard
    ano = request.args.get("ano", "").strip()
    query = Declaracao.query
    if ano:
        try:
            query = query.filter(Declaracao.ano_exercicio == int(ano))
        except ValueError:
            pass
    declaracoes = query.order_by(Declaracao.id.desc()).all()
    return render_template("declaracoes.html", declaracoes=declaracoes, status_list=STATUS_DECLARACAO, filtros={"q":"","ano":ano,"status":"","responsavel":"","pagamento":""}, filtro_titulo="Painel operacional")

@app.route("/dashboard/ir-a-pagar")
def dashboard_ir_a_pagar():
    guard = require_login()
    if guard:
        return guard
    declaracoes = Declaracao.query.filter(Declaracao.resultado == "A pagar").order_by(Declaracao.id.desc()).all()
    return render_template("declaracoes.html", declaracoes=declaracoes, status_list=STATUS_DECLARACAO, filtros={"q":"","ano":"","status":"","responsavel":"","pagamento":""}, filtro_titulo="Declarações com IR a pagar")

@app.route("/dashboard/restituicao")
def dashboard_restituicao():
    guard = require_login()
    if guard:
        return guard
    declaracoes = Declaracao.query.filter(Declaracao.resultado == "A restituir").order_by(Declaracao.id.desc()).all()
    return render_template("declaracoes.html", declaracoes=declaracoes, status_list=STATUS_DECLARACAO, filtros={"q":"","ano":"","status":"","responsavel":"","pagamento":""}, filtro_titulo="Declarações com restituição")

@app.route("/dashboard/em-andamento")
def dashboard_em_andamento():
    guard = require_login()
    if guard:
        return guard
    declaracoes = Declaracao.query.filter(Declaracao.status.in_(["Solicitação recebida", "Documentos pendentes", "Em andamento"])).order_by(Declaracao.id.desc()).all()
    return render_template("declaracoes.html", declaracoes=declaracoes, status_list=STATUS_DECLARACAO, filtros={"q":"","ano":"","status":"","responsavel":"","pagamento":""}, filtro_titulo="Declarações em andamento")

@app.route("/dashboard/clientes")
def dashboard_clientes():
    guard = require_login()
    if guard:
        return guard
    return redirect(url_for("clientes"))

@app.route("/alertas")
def alertas():
    guard = require_login()
    if guard:
        return guard
    hoje = date.today()
    procuracoes = Cliente.query.filter(
        Cliente.possui_procuracao.is_(True),
        Cliente.validade_procuracao.isnot(None),
        Cliente.validade_procuracao <= hoje + timedelta(days=30)
    ).order_by(Cliente.validade_procuracao.asc()).all()
    parcelas = Parcela.query.filter(
        Parcela.status == "Pendente",
        Parcela.data_vencimento <= hoje + timedelta(days=7)
    ).order_by(Parcela.data_vencimento.asc()).all()
    return render_template("alertas.html", procuracoes=procuracoes, parcelas=parcelas)

@app.route("/clientes")
def clientes():
    guard = require_login()
    if guard:
        return guard
    q = request.args.get("q", "").strip()
    possui_procuracao = request.args.get("possui_procuracao", "")
    acesso_validado = request.args.get("acesso_gov_validado", "")
    query = Cliente.query
    if q:
        query = query.filter(or_(Cliente.nome.ilike(f"%{q}%"), Cliente.cpf.ilike(f"%{q}%"), Cliente.email.ilike(f"%{q}%")))
    if possui_procuracao in ("sim","nao"):
        query = query.filter(Cliente.possui_procuracao.is_(possui_procuracao=="sim"))
    if acesso_validado in ("sim","nao"):
        query = query.filter(Cliente.acesso_gov_validado.is_(acesso_validado=="sim"))
    lista = query.order_by(Cliente.nome.asc()).all()
    return render_template("clientes.html", clientes=lista, filtros={"q":q,"possui_procuracao":possui_procuracao,"acesso_gov_validado":acesso_validado})

@app.route("/clientes/novo", methods=["GET", "POST"])
def cliente_novo():
    guard = require_login()
    if guard:
        return guard
    if request.method == "POST":
        c = Cliente(
            nome=request.form["nome"], cpf=request.form["cpf"], telefone=request.form.get("telefone"), email=request.form.get("email"),
            possui_procuracao=bool(request.form.get("possui_procuracao")),
            validade_procuracao=parse_date(request.form.get("validade_procuracao")),
            observacoes=request.form.get("observacoes"),
            possui_gov=bool(request.form.get("possui_gov")),
            acesso_gov_validado=bool(request.form.get("acesso_gov_validado")),
            obs_acesso_gov=request.form.get("obs_acesso_gov"),
        )
        db.session.add(c); db.session.commit()
        flash("Cliente cadastrado.")
        return redirect(url_for("clientes"))
    return render_template("cliente_form.html", cliente=None)

@app.route("/clientes/<int:cliente_id>/editar", methods=["GET", "POST"])
def cliente_editar(cliente_id):
    guard = require_login()
    if guard:
        return guard
    cliente = Cliente.query.get_or_404(cliente_id)
    if request.method == "POST":
        cliente.nome = request.form["nome"]; cliente.cpf = request.form["cpf"]; cliente.telefone = request.form.get("telefone"); cliente.email = request.form.get("email")
        cliente.possui_procuracao = bool(request.form.get("possui_procuracao"))
        cliente.validade_procuracao = parse_date(request.form.get("validade_procuracao"))
        cliente.observacoes = request.form.get("observacoes")
        cliente.possui_gov = bool(request.form.get("possui_gov"))
        cliente.acesso_gov_validado = bool(request.form.get("acesso_gov_validado"))
        cliente.obs_acesso_gov = request.form.get("obs_acesso_gov")
        db.session.commit()
        flash("Cliente atualizado.")
        return redirect(url_for("clientes"))
    return render_template("cliente_form.html", cliente=cliente)

@app.route("/clientes/importar", methods=["GET", "POST"])
def clientes_importar():
    guard = require_login()
    if guard:
        return guard
    if request.method == "POST":
        arquivo = request.files.get("arquivo")
        if not arquivo or not arquivo.filename:
            flash("Selecione um arquivo XLSX ou CSV.")
            return redirect(url_for("clientes_importar"))
        try:
            if arquivo.filename.lower().endswith(".csv"):
                df = pd.read_csv(arquivo)
            else:
                df = pd.read_excel(arquivo)
            inserted = 0
            updated = 0
            for _, row in df.fillna("").iterrows():
                cpf = str(row.get("CPF","")).strip()
                nome = str(row.get("Nome","")).strip()
                if not cpf or not nome:
                    continue
                cliente = Cliente.query.filter_by(cpf=cpf).first()
                if cliente:
                    updated += 1
                else:
                    cliente = Cliente(cpf=cpf, nome=nome)
                    db.session.add(cliente)
                    inserted += 1
                cliente.nome = nome
                cliente.telefone = str(row.get("Telefone","")).strip() or None
                cliente.email = str(row.get("Email", row.get("E-mail",""))).strip() or None
                cliente.possui_procuracao = to_bool(row.get("Possui_Procuracao", row.get("Possui procuração","")))
                v = str(row.get("Validade_Procuracao", row.get("Validade procuração",""))).strip()
                if v:
                    try:
                        cliente.validade_procuracao = pd.to_datetime(v).date()
                    except Exception:
                        pass
                cliente.possui_gov = to_bool(row.get("Possui_GOV", row.get("Possui GOV.BR","")))
                cliente.acesso_gov_validado = to_bool(row.get("Acesso_GOV_Validado", row.get("Acesso GOV validado","")))
                cliente.obs_acesso_gov = str(row.get("Obs_Acesso_GOV","")).strip() or None
                cliente.observacoes = str(row.get("Observacoes","")).strip() or None
            db.session.commit()
            flash(f"Importação concluída. Inseridos: {inserted}. Atualizados: {updated}.")
            return redirect(url_for("clientes"))
        except Exception as e:
            flash(f"Erro na importação: {e}")
            return redirect(url_for("clientes_importar"))
    return render_template("clientes_importar.html")

@app.route("/clientes/modelo-importacao")
def clientes_modelo_importacao():
    guard = require_login()
    if guard:
        return guard
    df = pd.DataFrame([{
        "Nome":"Cliente Exemplo",
        "CPF":"000.000.000-00",
        "Telefone":"51999999999",
        "Email":"cliente@email.com",
        "Possui_Procuracao":"Sim",
        "Validade_Procuracao":"2026-12-31",
        "Possui_GOV":"Sim",
        "Acesso_GOV_Validado":"Não",
        "Obs_Acesso_GOV":"Acesso pendente",
        "Observacoes":""
    }])
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Modelo")
    output.seek(0)
    return send_file(output, as_attachment=True, download_name="modelo_importacao_clientes.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

@app.route("/declaracoes")
def declaracoes():
    guard = require_login()
    if guard:
        return guard
    q = request.args.get("q","").strip()
    ano = request.args.get("ano","").strip()
    status = request.args.get("status","").strip()
    responsavel = request.args.get("responsavel","").strip()
    pagamento = request.args.get("pagamento","").strip()
    query = Declaracao.query.join(Cliente)
    if q:
        query = query.filter(or_(Cliente.nome.ilike(f"%{q}%"), Cliente.cpf.ilike(f"%{q}%")))
    if ano:
        try:
            query = query.filter(Declaracao.ano_exercicio == int(ano))
        except ValueError:
            pass
    if status:
        query = query.filter(Declaracao.status == status)
    if responsavel:
        query = query.filter(Declaracao.responsavel.ilike(f"%{responsavel}%"))
    lista = query.order_by(Declaracao.id.desc()).all()
    if pagamento:
        lista = [d for d in lista if d.status_pagamento == {"nao_pago":"Não pago","parcial":"Parcial","pago":"Pago"}.get(pagamento, d.status_pagamento)]
    return render_template("declaracoes.html", declaracoes=lista, status_list=STATUS_DECLARACAO, filtros={"q":q,"ano":ano,"status":status,"responsavel":responsavel,"pagamento":pagamento}, filtro_titulo=None)

@app.route("/declaracoes/nova", methods=["GET", "POST"])
def declaracao_nova():
    guard = require_login()
    if guard:
        return guard
    clientes = Cliente.query.order_by(Cliente.nome.asc()).all()
    if request.method == "POST":
        d = Declaracao(
            cliente_id=int(request.form["cliente_id"]),
            ano_exercicio=int(request.form["ano_exercicio"]),
            data_solicitacao=parse_date(request.form.get("data_solicitacao")) or date.today(),
            status=request.form.get("status") or "Solicitação recebida",
            responsavel=request.form.get("responsavel"),
            checklist_documentos=request.form.get("checklist_documentos"),
            obs_internas=request.form.get("obs_internas"),
            valor_cobrado=float(request.form.get("valor_cobrado") or 0),
            valor_pago=float(request.form.get("valor_pago") or 0),
            forma_pagamento=request.form.get("forma_pagamento"),
            data_pagamento=parse_date(request.form.get("data_pagamento")),
            obs_financeiras=request.form.get("obs_financeiras"),
            resultado=request.form.get("resultado") or "Sem saldo",
            valor_imposto_pagar=float(request.form.get("valor_imposto_pagar") or 0),
            valor_restituicao=float(request.form.get("valor_restituicao") or 0),
            qtd_parcelas_imposto=int(request.form.get("qtd_parcelas_imposto") or 0),
        )
        db.session.add(d); db.session.commit(); gerar_parcelas(d)
        flash("Declaração cadastrada.")
        return redirect(url_for("declaracoes"))
    return render_template("declaracao_form.html", declaracao=None, clientes=clientes, status_list=STATUS_DECLARACAO, resultados=RESULTADOS)

@app.route("/declaracoes/<int:declaracao_id>/editar", methods=["GET", "POST"])
def declaracao_editar(declaracao_id):
    guard = require_login()
    if guard:
        return guard
    declaracao = Declaracao.query.get_or_404(declaracao_id)
    clientes = Cliente.query.order_by(Cliente.nome.asc()).all()
    if request.method == "POST":
        declaracao.cliente_id = int(request.form["cliente_id"]); declaracao.ano_exercicio = int(request.form["ano_exercicio"])
        declaracao.data_solicitacao = parse_date(request.form.get("data_solicitacao")) or declaracao.data_solicitacao
        declaracao.status = request.form.get("status") or declaracao.status
        declaracao.responsavel = request.form.get("responsavel"); declaracao.checklist_documentos = request.form.get("checklist_documentos")
        declaracao.obs_internas = request.form.get("obs_internas"); declaracao.valor_cobrado = float(request.form.get("valor_cobrado") or 0)
        declaracao.valor_pago = float(request.form.get("valor_pago") or 0); declaracao.forma_pagamento = request.form.get("forma_pagamento")
        declaracao.data_pagamento = parse_date(request.form.get("data_pagamento")); declaracao.obs_financeiras = request.form.get("obs_financeiras")
        declaracao.resultado = request.form.get("resultado") or declaracao.resultado
        declaracao.valor_imposto_pagar = float(request.form.get("valor_imposto_pagar") or 0)
        declaracao.valor_restituicao = float(request.form.get("valor_restituicao") or 0)
        declaracao.qtd_parcelas_imposto = int(request.form.get("qtd_parcelas_imposto") or 0)
        db.session.commit(); gerar_parcelas(declaracao, recriar=True)
        flash("Declaração atualizada.")
        return redirect(url_for("declaracoes"))
    return render_template("declaracao_form.html", declaracao=declaracao, clientes=clientes, status_list=STATUS_DECLARACAO, resultados=RESULTADOS)

@app.route("/usuarios")
def usuarios():
    guard = require_login()
    if guard:
        return guard
    admin_guard = require_admin()
    if admin_guard:
        return admin_guard
    lista = User.query.order_by(User.nome.asc()).all()
    return render_template("usuarios.html", usuarios=lista)

@app.route("/usuarios/novo", methods=["GET", "POST"])
def usuario_novo():
    guard = require_login()
    if guard:
        return guard
    admin_guard = require_admin()
    if admin_guard:
        return admin_guard
    if request.method == "POST":
        u = User(
            nome=request.form["nome"],
            email=request.form["email"],
            perfil=request.form["perfil"],
            ativo=bool(request.form.get("ativo")),
            password_hash=generate_password_hash(request.form["senha"], method="pbkdf2:sha256")
        )
        db.session.add(u); db.session.commit()
        flash("Usuário cadastrado.")
        return redirect(url_for("usuarios"))
    return render_template("usuario_form.html", usuario=None)

@app.route("/usuarios/<int:user_id>/editar", methods=["GET", "POST"])
def usuario_editar(user_id):
    guard = require_login()
    if guard:
        return guard
    admin_guard = require_admin()
    if admin_guard:
        return admin_guard
    usuario = User.query.get_or_404(user_id)
    if request.method == "POST":
        usuario.nome = request.form["nome"]
        usuario.email = request.form["email"]
        usuario.perfil = request.form["perfil"]
        usuario.ativo = bool(request.form.get("ativo"))
        if request.form.get("senha"):
            usuario.password_hash = generate_password_hash(request.form["senha"], method="pbkdf2:sha256")
        db.session.commit()
        flash("Usuário atualizado.")
        return redirect(url_for("usuarios"))
    return render_template("usuario_form.html", usuario=usuario)

@app.route("/export/clientes.xlsx")
def export_clientes():
    guard = require_login()
    if guard:
        return guard
    rows = Cliente.query.order_by(Cliente.nome.asc()).all()
    df = pd.DataFrame([{
        "ID": c.id, "Nome": c.nome, "CPF": c.cpf, "Telefone": c.telefone, "E-mail": c.email,
        "Possui procuração": "Sim" if c.possui_procuracao else "Não", "Validade procuração": c.validade_procuracao,
        "Possui GOV.BR": "Sim" if c.possui_gov else "Não", "Acesso GOV validado": "Sim" if c.acesso_gov_validado else "Não",
    } for c in rows])
    return dataframe_to_excel(df, "clientes.xlsx")

@app.route("/export/declaracoes.xlsx")
def export_declaracoes():
    guard = require_login()
    if guard:
        return guard
    rows = Declaracao.query.order_by(Declaracao.id.desc()).all()
    df = pd.DataFrame([{
        "ID": d.id, "Cliente": d.cliente.nome, "CPF": d.cliente.cpf, "Ano exercício": d.ano_exercicio,
        "Status": d.status, "Responsável": d.responsavel, "Valor cobrado": d.valor_cobrado,
        "Valor pago": d.valor_pago, "Valor pendente": d.valor_pendente, "Status pagamento": d.status_pagamento,
        "Resultado": d.resultado, "IR a pagar": d.valor_imposto_pagar, "Restituição": d.valor_restituicao,
    } for d in rows])
    return dataframe_to_excel(df, "declaracoes.xlsx")

def dataframe_to_excel(df, filename):
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Dados")
    output.seek(0)
    return send_file(output, as_attachment=True, download_name=filename, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

@app.route("/relatorios")
def relatorios():
    guard = require_login()
    if guard:
        return guard
    declaracoes = Declaracao.query.order_by(Declaracao.id.desc()).limit(20).all()
    return render_template("relatorios.html", declaracoes=declaracoes)

@app.route("/relatorios/declaracoes.pdf")
def relatorio_pdf():
    guard = require_login()
    if guard:
        return guard
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4
    c.setFillColor(colors.HexColor("#111827")); c.rect(0, height - 70, width, 70, fill=1, stroke=0)
    c.setFillColor(colors.HexColor("#F2B632")); c.setFont("Helvetica-Bold", 20); c.drawString(40, height - 45, "Hamburgo IRPF")
    c.setFillColor(colors.white); c.setFont("Helvetica", 10); c.drawString(40, height - 60, "Relatório operacional de declarações")
    y = height - 95
    c.setFillColor(colors.black); c.setFont("Helvetica-Bold", 10)
    headers = ["Cliente", "Ano", "Status", "Pago", "Pendente"]
    x_positions = [40, 245, 295, 395, 470]
    for idx, h in enumerate(headers): c.drawString(x_positions[idx], y, h)
    y -= 12; c.line(40, y, width - 40, y); y -= 16
    c.setFont("Helvetica", 9)
    for d in Declaracao.query.order_by(Declaracao.id.desc()).limit(30).all():
        if y < 50: c.showPage(); y = height - 50
        c.drawString(40, y, str(d.cliente.nome[:34])); c.drawString(245, y, str(d.ano_exercicio)); c.drawString(295, y, str(d.status[:16]))
        c.drawRightString(450, y, f"R$ {d.valor_pago:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        c.drawRightString(555, y, f"R$ {d.valor_pendente:,.2f}".replace(",", "X").replace(".", ",").replace("X", "."))
        y -= 16
    c.save(); buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name="relatorio_declaracoes_hamburgo.pdf", mimetype="application/pdf")

@app.route("/init-db")
def init_db():
    with app.app_context():
        db.drop_all(); db.create_all()
        admin = User(email="admin@exemplo.com", nome="Administrador", perfil="admin", ativo=True,
                     password_hash=generate_password_hash("admin123", method="pbkdf2:sha256"))
        db.session.add(admin)
        clientes_seed = [
            Cliente(nome="Ana Pereira", cpf="111.111.111-11", telefone="51999990001", email="ana@email.com", possui_procuracao=True, validade_procuracao=date.today()+timedelta(days=12), possui_gov=True, acesso_gov_validado=True),
            Cliente(nome="Bruno Silva", cpf="222.222.222-22", telefone="51999990002", email="bruno@email.com", possui_procuracao=True, validade_procuracao=date.today()-timedelta(days=2), possui_gov=True, acesso_gov_validado=False),
            Cliente(nome="Carlos Souza", cpf="333.333.333-33", telefone="51999990003", email="carlos@email.com", possui_procuracao=False, possui_gov=True, acesso_gov_validado=True),
            Cliente(nome="Daniela Costa", cpf="444.444.444-44", telefone="51999990004", email="daniela@email.com", possui_procuracao=True, validade_procuracao=date.today()+timedelta(days=26), possui_gov=False, acesso_gov_validado=False),
        ]
        db.session.add_all(clientes_seed); db.session.commit()
        declaracoes_seed = [
            Declaracao(cliente_id=clientes_seed[0].id, ano_exercicio=2025, status="Solicitação recebida", responsavel="Alexandre", valor_cobrado=250, valor_pago=0, resultado="Sem saldo"),
            Declaracao(cliente_id=clientes_seed[1].id, ano_exercicio=2025, status="Documentos pendentes", responsavel="Equipe Fiscal", valor_cobrado=300, valor_pago=100, resultado="A pagar", valor_imposto_pagar=1200, qtd_parcelas_imposto=4),
            Declaracao(cliente_id=clientes_seed[2].id, ano_exercicio=2025, status="Em andamento", responsavel="Alexandre", valor_cobrado=350, valor_pago=350, resultado="A restituir", valor_restituicao=870),
            Declaracao(cliente_id=clientes_seed[3].id, ano_exercicio=2025, status="Finalizada", responsavel="Camila", valor_cobrado=400, valor_pago=400, resultado="A pagar", valor_imposto_pagar=620, qtd_parcelas_imposto=2),
            Declaracao(cliente_id=clientes_seed[0].id, ano_exercicio=2024, status="Entregue ao cliente", responsavel="Camila", valor_cobrado=220, valor_pago=220, resultado="Sem saldo"),
        ]
        db.session.add_all(declaracoes_seed); db.session.commit()
        for d in declaracoes_seed: gerar_parcelas(d)
    return "Banco inicializado com sucesso. Use admin@exemplo.com / admin123"

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=False)
