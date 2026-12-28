from flask import Blueprint
from flask import redirect
from flask import render_template
from flask import request
from flask import url_for
from flask_login import current_user
from flask_login import login_required
from flask_login import login_user
from flask_login import logout_user
from sqlalchemy.exc import IntegrityError
from urllib.parse import urlsplit

from app.extensions import db
from app.forms import LoginForm
from app.forms import RegistrationForm
from app.models import User

server_bp = Blueprint('main', __name__)


@server_bp.route('/')
def index():
    return render_template("index.html", title='Home Page')


@server_bp.route('/login/', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user is None or not user.check_password(form.password.data):
            error = 'Invalid username or password'
            return render_template('login.html', form=form, error=error)

        login_user(user, remember=form.remember_me.data)
        next_page = request.args.get('next')
        if (
            not next_page
            or not next_page.startswith('/')
            or next_page.startswith('//')
            or '\\' in next_page
            or urlsplit(next_page).scheme
            or urlsplit(next_page).netloc
        ):
            next_page = url_for('main.index')
        return redirect(next_page)

    return render_template('login.html', title='Sign In', form=form)


@server_bp.route('/logout/')
@login_required
def logout():
    logout_user()

    return redirect(url_for('main.index'))


@server_bp.route('/register/', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))

    form = RegistrationForm()
    if form.validate_on_submit():
        username = (form.username.data or '').strip()
        if not username:
            return (
                render_template(
                    'register.html',
                    title='Register',
                    form=form,
                    error='Username is required',
                ),
                400,
            )

        if User.query.filter_by(username=username).first() is not None:
            return (
                render_template(
                    'register.html',
                    title='Register',
                    form=form,
                    error='Username is already registered',
                ),
                409,
            )

        user = User(username=username)
        user.set_password(form.password.data)
        db.session.add(user)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return (
                render_template(
                    'register.html',
                    title='Register',
                    form=form,
                    error='Username is already registered',
                ),
                409,
            )

        return redirect(url_for('main.login'))

    return render_template('register.html', title='Register', form=form)
