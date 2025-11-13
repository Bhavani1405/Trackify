import os
from functools import wraps
from flask import Flask, render_template, redirect, url_for, request, flash, session, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from flask_bcrypt import Bcrypt
from flask_socketio import SocketIO, join_room, leave_room
from sqlalchemy.orm import joinedload
from sqlalchemy import or_, and_

# --- Flask App Configuration ---
app = Flask(__name__)
app.config['SECRET_KEY'] = 'your_secret_key_here'
app.config['SQLALCHEMY_DATABASE_URI'] = 'postgresql://postgres:Vani%401405@localhost/restaurant_db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

# --- Initialize Extensions ---
db = SQLAlchemy(app)
bcrypt = Bcrypt(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message_category = 'info'
socketio = SocketIO(app)

# ===========================
# MODELS
# ===========================
class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(128), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # 'customer', 'restaurant', 'agent'

    restaurant = db.relationship('Restaurant', back_populates='user', uselist=False)
    orders = db.relationship('Order', backref='customer', lazy=True, foreign_keys='Order.customer_id')
    assigned_orders = db.relationship('Order', backref='assigned_agent', lazy=True, foreign_keys='Order.agent_id')

    def set_password(self, password):
        self.password_hash = bcrypt.generate_password_hash(password).decode('utf-8')

    def check_password(self, password):
        return bcrypt.check_password_hash(self.password_hash, password)


class Restaurant(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), unique=True, nullable=False)
    name = db.Column(db.String(100), nullable=False)
    address = db.Column(db.String(200), nullable=False)
    cuisine_type = db.Column(db.String(50), nullable=False)

    user = db.relationship('User', back_populates='restaurant')
    menu_items = db.relationship('MenuItem', back_populates='restaurant', lazy=True, cascade="all, delete-orphan")
    orders = db.relationship('Order', backref='restaurant', lazy=True)
    reviews = db.relationship('Review', backref='restaurant', lazy=True)


class MenuItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    restaurant_id = db.Column(db.Integer, db.ForeignKey('restaurant.id'), nullable=False)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    price = db.Column(db.Float, nullable=False)
    restaurant = db.relationship('Restaurant', back_populates='menu_items')


class Order(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    customer_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    restaurant_id = db.Column(db.Integer, db.ForeignKey('restaurant.id'), nullable=False)
    agent_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    customer_name = db.Column(db.String(100), nullable=False)
    customer_address = db.Column(db.String(200), nullable=False)
    customer_phone = db.Column(db.String(20), nullable=False)
    total_price = db.Column(db.Float, nullable=False)
    status = db.Column(db.String(30), nullable=False, default='Placed')
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())

    items = db.relationship('OrderItem', backref='order', lazy=True, cascade="all, delete-orphan")
    agent = db.relationship('User', foreign_keys=[agent_id])


class OrderItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), nullable=False)
    menu_item_id = db.Column(db.Integer, db.ForeignKey('menu_item.id'), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    price_per_item = db.Column(db.Float, nullable=False)
    menu_item = db.relationship('MenuItem')


class Review(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey('order.id'), unique=True, nullable=False)
    restaurant_id = db.Column(db.Integer, db.ForeignKey('restaurant.id'), nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=db.func.current_timestamp())

    order = db.relationship('Order', backref=db.backref('review', uselist=False))
    customer = db.relationship('User')

# ===========================
# LOGIN LOADER
# ===========================
@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# ===========================
# DECORATORS
# ===========================
def restaurant_required(f):
    @wraps(f)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user.role != 'restaurant':
            flash('Access denied.', 'danger')
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return wrapper

def agent_required(f):
    @wraps(f)
    @login_required
    def wrapper(*args, **kwargs):
        if current_user.role != 'agent':
            flash('Access denied.', 'danger')
            return redirect(url_for('home'))
        return f(*args, **kwargs)
    return wrapper

# ===========================
# HELPERS
# ===========================
def get_cart_details():
    cart = session.get('cart', {})
    cart_items, total = [], 0
    for item_id, qty in cart.items():
        item = MenuItem.query.get(int(item_id))
        if item:
            cart_items.append({'item': item, 'quantity': qty})
            total += item.price * qty
    return cart_items, total

# ===========================
# BASIC HOME / INDEX ROUTE
# ===========================
@app.route('/')
@app.route('/home')
def home():
    # show restaurants on home page
    query = request.args.get('q', '').strip()
    cuisine = request.args.get('cuisine', '').strip()

    restaurants_query = Restaurant.query
    if query:
        like_pattern = f"%{query}%"
        restaurants_query = restaurants_query.filter(
            (Restaurant.name.ilike(like_pattern)) |
            (Restaurant.address.ilike(like_pattern)) |
            (Restaurant.cuisine_type.ilike(like_pattern))
        )
    if cuisine:
        cuisine_pattern = f"%{cuisine}%"
        restaurants_query = restaurants_query.filter(Restaurant.cuisine_type.ilike(cuisine_pattern))

    restaurants = restaurants_query.all()
    cuisines_rows = db.session.query(Restaurant.cuisine_type).distinct().all()
    cuisines = [c[0] for c in cuisines_rows if c[0]]

    return render_template('home.html', restaurants=restaurants, query=query, cuisines=cuisines, selected_cuisine=cuisine)

# ===========================
# AUTH ROUTES
# ===========================
@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('home'))
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        role = request.form.get('role', 'customer')
        if User.query.filter_by(email=email).first():
            flash('Email already registered.', 'warning')
            return redirect(url_for('login'))
        user = User(email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        login_user(user)
        flash('Registration successful!', 'success')
        if role == 'restaurant':
            return redirect(url_for('create_profile'))
        elif role == 'agent':
            return redirect(url_for('agent_dashboard'))
        return redirect(url_for('home'))
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        if current_user.role == 'restaurant':
            return redirect(url_for('manage_menu') if current_user.restaurant else url_for('create_profile'))
        if current_user.role == 'agent':
            return redirect(url_for('agent_dashboard'))
        return redirect(url_for('home'))
    if request.method == 'POST':
        email = request.form['email'].strip().lower()
        password = request.form['password']
        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            login_user(user)
            flash('Login successful!', 'success')
            if user.role == 'restaurant':
                return redirect(url_for('manage_menu') if user.restaurant else url_for('create_profile'))
            elif user.role == 'agent':
                return redirect(url_for('agent_dashboard'))
            return redirect(url_for('home'))
        flash('Invalid credentials.', 'danger')
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    session.pop('cart', None)
    flash('Logged out successfully.', 'info')
    return redirect(url_for('home'))

# ===========================
# RESTAURANT ROUTES (owner)
# ===========================
@app.route('/restaurant/<int:restaurant_id>')
def restaurant_menu(restaurant_id):
    restaurant = Restaurant.query.get_or_404(restaurant_id)
    return render_template('restaurant_menu.html', restaurant=restaurant, menu_items=restaurant.menu_items)

@app.route('/dashboard/profile', methods=['GET', 'POST'])
@restaurant_required
def create_profile():
    if current_user.restaurant:
        return redirect(url_for('manage_menu'))
    if request.method == 'POST':
        restaurant = Restaurant(
            name=request.form['name'],
            address=request.form['address'],
            cuisine_type=request.form['cuisine_type'],
            user_id=current_user.id
        )
        db.session.add(restaurant)
        db.session.commit()
        flash('Profile created successfully!', 'success')
        return redirect(url_for('manage_menu'))
    return render_template('create_profile.html')

@app.route('/dashboard/menu', methods=['GET', 'POST'])
@restaurant_required
def manage_menu():
    restaurant = current_user.restaurant
    if not restaurant:
        return redirect(url_for('create_profile'))
    if request.method == 'POST':
        try:
            price = float(request.form['price'])
        except ValueError:
            flash('Invalid price.', 'warning')
            return redirect(url_for('manage_menu'))
        item = MenuItem(
            name=request.form['name'],
            description=request.form['description'],
            price=price,
            restaurant_id=restaurant.id
        )
        db.session.add(item)
        db.session.commit()
        flash('Menu item added successfully!', 'success')
        return redirect(url_for('manage_menu'))
    menu_items = MenuItem.query.filter_by(restaurant_id=restaurant.id).all()
    return render_template('manage_menu.html', restaurant=restaurant, menu_items=menu_items)

@app.route('/dashboard/menu/delete/<int:item_id>', methods=['POST'])
@restaurant_required
def delete_menu_item(item_id):
    item = MenuItem.query.get_or_404(item_id)
    if not item.restaurant or item.restaurant.user_id != current_user.id:
        abort(403)
    db.session.delete(item)
    db.session.commit()
    flash('Item deleted successfully.', 'info')
    return redirect(url_for('manage_menu'))

@app.route('/dashboard/orders')
@restaurant_required
def restaurant_orders():
    restaurant = current_user.restaurant
    show_all = request.args.get('show_all') == '1'
    if show_all:
        orders = Order.query.order_by(Order.created_at.desc()).all()
    else:
        orders = Order.query.filter_by(restaurant_id=restaurant.id).order_by(Order.created_at.desc()).all()
    return render_template('restaurant_orders.html', orders=orders, restaurant=restaurant)

@app.route('/dashboard/order/update/<int:order_id>', methods=['POST'])
@restaurant_required
def update_order(order_id):
    order = Order.query.get_or_404(order_id)
    new_status = request.form.get('status')
    if new_status not in ['Preparing', 'Ready for Pickup', 'Rejected', 'Delivered']:
        flash('Invalid status.', 'warning')
        return redirect(url_for('restaurant_orders'))
    order.status = new_status
    db.session.commit()
    socketio.emit('status_update', {'status': new_status, 'order_id': order_id}, room=f"order_{order_id}")
    flash(f'Order #{order.id} updated to {new_status}.', 'success')
    return redirect(url_for('restaurant_orders'))

# ===========================
# CUSTOMER ROUTES
# ===========================
@app.route('/cart')
@login_required
def view_cart():
    cart_items, total = get_cart_details()
    return render_template('cart.html', cart_items=cart_items, total_price=total)

@app.route('/cart/add/<int:item_id>', methods=['POST'])
@login_required
def add_to_cart(item_id):
    if current_user.role != 'customer':
        flash('Only customers can order.', 'danger')
        return redirect(url_for('home'))
    cart = session.get('cart', {})
    cart[str(item_id)] = cart.get(str(item_id), 0) + 1
    session['cart'] = cart
    flash('Item added to cart.', 'success')
    return redirect(url_for('view_cart'))

@app.route('/checkout', methods=['GET', 'POST'])
@login_required
def checkout():
    cart_items, total = get_cart_details()
    if not cart_items:
        flash('Cart is empty.', 'warning')
        return redirect(url_for('home'))
    if request.method == 'POST':
        first_item = cart_items[0]['item'] if cart_items else None
        if not first_item:
            flash('Cart is invalid.', 'danger')
            return redirect(url_for('view_cart'))
        order = Order(
            customer_id=current_user.id,
            restaurant_id=first_item.restaurant_id,
            customer_name=request.form.get('name', '').strip(),
            customer_address=request.form.get('address', '').strip(),
            customer_phone=request.form.get('phone', '').strip(),
            total_price=total
        )
        db.session.add(order)
        db.session.commit()
        for c in cart_items:
            db.session.add(OrderItem(
                order_id=order.id,
                menu_item_id=c['item'].id,
                quantity=c['quantity'],
                price_per_item=c['item'].price
            ))
        db.session.commit()
        session.pop('cart', None)
        try:
            socketio.emit('new_order', {'order_id': order.id}, room=f"restaurant_{order.restaurant_id}")
        except Exception:
            pass
        flash('Order placed successfully!', 'success')
        return redirect(url_for('order_details', order_id=order.id))
    return render_template('checkout.html', cart_items=cart_items, total_price=total)

@app.route('/order/<int:order_id>')
@login_required
def order_details(order_id):
    order = Order.query.get_or_404(order_id)
    if current_user.role == 'customer' and order.customer_id != current_user.id:
        flash('Access denied.', 'danger')
        return redirect(url_for('home'))
    if current_user.role == 'restaurant' and (not current_user.restaurant or order.restaurant_id != current_user.restaurant.id):
        flash('Access denied.', 'danger')
        return redirect(url_for('home'))
    return render_template('order_details.html', order=order)

@app.route('/order/<int:order_id>/review', methods=['GET', 'POST'])
@login_required
def review_order(order_id):
    order = Order.query.get_or_404(order_id)
    if current_user.role != 'customer' or order.customer_id != current_user.id:
        flash('Access denied.', 'danger')
        return redirect(url_for('home'))
    if order.status != 'Delivered':
        flash('You can only review delivered orders.', 'warning')
        return redirect(url_for('order_details', order_id=order_id))
    existing = Review.query.filter_by(order_id=order.id).first()
    if existing:
        flash('You have already reviewed this order.', 'info')
        return redirect(url_for('order_details', order_id=order_id))
    if request.method == 'POST':
        try:
            rating = int(request.form.get('rating', 0))
        except ValueError:
            rating = 0
        if rating < 1 or rating > 5:
            flash('Please provide a rating between 1 and 5.', 'warning')
            return redirect(url_for('review_order', order_id=order_id))
        comment = request.form.get('comment', '').strip()
        review = Review(
            order_id=order.id,
            restaurant_id=order.restaurant_id,
            customer_id=current_user.id,
            rating=rating,
            comment=comment
        )
        db.session.add(review)
        db.session.commit()
        flash('Thank you for your feedback!', 'success')
        return redirect(url_for('order_details', order_id=order_id))
    return render_template('review_order.html', order=order)

@app.route('/my_orders')
@login_required
def my_orders():
    orders = Order.query.filter_by(customer_id=current_user.id).order_by(Order.created_at.desc()).all()
    return render_template('my_orders.html', orders=orders)

# ===========================
# AGENT ROUTES
# ===========================
@app.route('/agent/dashboard')
@agent_required
def agent_dashboard():
    filter_type = request.args.get('filter', 'all')
    q = request.args.get('q', '').strip()
    if filter_type == 'my':
        orders_query = Order.query.filter(Order.agent_id == current_user.id)
    else:
        orders_query = Order.query.filter(
            or_(
                Order.status.in_(['Ready for Pickup', 'Picked Up']),
                and_(Order.status == 'Delivered', Order.agent_id == current_user.id)
            )
        )
    if q:
        if q.isdigit():
            orders_query = orders_query.filter(Order.id == int(q))
        else:
            like_pattern = f"%{q}%"
            orders_query = orders_query.filter(Order.customer_name.ilike(like_pattern))

    orders = orders_query.options(
        joinedload(Order.items).joinedload(OrderItem.menu_item),
        joinedload(Order.review).joinedload(Review.customer)
    ).order_by(Order.created_at.desc()).all()

    return render_template('agent_dashboard.html', orders=orders, filter_type=filter_type, q=q)

@app.route('/agent/accept/<int:order_id>', methods=['POST'])
@agent_required
def agent_accept_order(order_id):
    order = Order.query.get_or_404(order_id)
    if order.status != 'Ready for Pickup':
        flash('Order is no longer available.', 'warning')
        return redirect(url_for('agent_dashboard'))
    order.status = 'Picked Up'
    order.agent_id = current_user.id
    db.session.commit()
    socketio.emit('status_update', {
        'status': 'Picked Up',
        'agent_name': current_user.email.split('@')[0],
        'order_id': order.id
    }, room=f"order_{order.id}")
    flash(f'You accepted Order #{order.id}.', 'success')
    return redirect(url_for('agent_dashboard'))

@app.route('/agent/deliver/<int:order_id>', methods=['POST'])
@agent_required
def agent_mark_delivered(order_id):
    order = Order.query.get_or_404(order_id)
    if order.agent_id != current_user.id or order.status != 'Picked Up':
        flash('You cannot mark this order as delivered.', 'warning')
        return redirect(url_for('agent_dashboard'))
    order.status = 'Delivered'
    db.session.commit()
    socketio.emit('status_update', {'status': 'Delivered', 'order_id': order.id}, room=f"order_{order.id}")
    socketio.emit('status_update', {'status': 'Delivered', 'order_id': order.id}, room=f"restaurant_{order.restaurant_id}")
    flash(f'Order #{order.id} marked as delivered.', 'success')
    return redirect(url_for('agent_dashboard'))

# ===========================
# SOCKET.IO HANDLERS
# ===========================
@socketio.on('join_order_room')
def handle_join_order_room(data):
    join_room(f"order_{data.get('order_id')}")

@socketio.on('leave_order_room')
def handle_leave_order_room(data):
    leave_room(f"order_{data.get('order_id')}")

@socketio.on('join_restaurant_room')
def handle_join_restaurant_room(data):
    join_room(f"restaurant_{data.get('restaurant_id')}")

@socketio.on('leave_restaurant_room')
def handle_leave_restaurant_room(data):
    leave_room(f"restaurant_{data.get('restaurant_id')}")

# ===========================
# MAIN
# ===========================
if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    socketio.run(app, debug=True)
