-- Reference DDL; managed by python -m app.migrate. Do not apply separately.
BEGIN;
CREATE TABLE categories (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(100) NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name)
);
CREATE TABLE rate_limits (
	key VARCHAR(100) NOT NULL, 
	"window" BIGINT NOT NULL, 
	hits BIGINT NOT NULL, 
	PRIMARY KEY (key)
);
CREATE TABLE stores (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	address VARCHAR(300), 
	opens VARCHAR(5), 
	closes VARCHAR(5), 
	timezone VARCHAR(60) NOT NULL, 
	active BOOLEAN NOT NULL, 
	strict_stock BOOLEAN NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE users (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	telegram_id VARCHAR(40), 
	role VARCHAR(20) NOT NULL, 
	active BOOLEAN NOT NULL, 
	permissions JSON NOT NULL, 
	PRIMARY KEY (id), 
	CHECK (role in ('owner','manager','seller')), 
	UNIQUE (telegram_id)
);
CREATE TABLE audit_log (
	id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	action VARCHAR(100) NOT NULL, 
	target VARCHAR(100) NOT NULL, 
	details JSON NOT NULL, 
	created BIGINT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE invitations (
	token_hash VARCHAR(64) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	expires BIGINT NOT NULL, 
	used BIGINT, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE login_links (
	token_hash VARCHAR(64) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	expires BIGINT NOT NULL, 
	used BIGINT, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE notifications (
	id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	dedupe VARCHAR(200) NOT NULL, 
	text VARCHAR(3500) NOT NULL, 
	created BIGINT NOT NULL, 
	sent BIGINT, 
	attempts BIGINT NOT NULL, 
	next_attempt BIGINT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	UNIQUE (dedupe)
);
CREATE TABLE products (
	id VARCHAR(36) NOT NULL, 
	article VARCHAR(50) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	brand VARCHAR(100), 
	category_id VARCHAR(36) NOT NULL, 
	description VARCHAR(2000), 
	material VARCHAR(100), 
	season VARCHAR(100), 
	supplier VARCHAR(200), 
	price BIGINT NOT NULL, 
	promo BIGINT, 
	created BIGINT NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	CHECK (price >= 0 and (promo is null or (promo >= 0 and promo <= price))), 
	UNIQUE (article), 
	FOREIGN KEY(category_id) REFERENCES categories (id)
);
CREATE TABLE sessions (
	token_hash VARCHAR(64) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	expires BIGINT NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE shifts (
	id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	business_date VARCHAR(10) NOT NULL, 
	opened BIGINT NOT NULL, 
	closed BIGINT, 
	PRIMARY KEY (id), 
	UNIQUE (store_id, user_id, business_date), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE stock_receipts (
	id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	created BIGINT NOT NULL, 
	comment VARCHAR(1000), 
	PRIMARY KEY (id), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE user_stores (
	user_id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	UNIQUE (user_id, store_id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(store_id) REFERENCES stores (id)
);
CREATE TABLE daily_reports (
	id VARCHAR(36) NOT NULL, 
	shift_id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	status VARCHAR(30) NOT NULL, 
	created BIGINT NOT NULL, 
	cash_expected BIGINT NOT NULL, 
	noncash_expected BIGINT NOT NULL, 
	cash_actual BIGINT NOT NULL, 
	noncash_actual BIGINT NOT NULL, 
	expenses BIGINT NOT NULL, 
	revenue BIGINT NOT NULL, 
	units BIGINT NOT NULL, 
	count BIGINT NOT NULL, 
	comment VARCHAR(2000), 
	discrepancy_reason VARCHAR(1000), 
	PRIMARY KEY (id), 
	UNIQUE (shift_id), 
	FOREIGN KEY(shift_id) REFERENCES shifts (id), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE expenses (
	id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	category VARCHAR(100) NOT NULL, 
	amount BIGINT NOT NULL, 
	created BIGINT NOT NULL, 
	comment VARCHAR(1000), 
	shift_id VARCHAR(36), 
	PRIMARY KEY (id), 
	CHECK (amount >= 0), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(shift_id) REFERENCES shifts (id)
);
CREATE TABLE photos (
	id VARCHAR(36) NOT NULL, 
	product_id VARCHAR(36) NOT NULL, 
	data BYTEA NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(product_id) REFERENCES products (id)
);
CREATE TABLE sales (
	id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	shift_id VARCHAR(36) NOT NULL, 
	idem VARCHAR(100) NOT NULL, 
	request_hash VARCHAR(64) NOT NULL, 
	created BIGINT NOT NULL, 
	gross BIGINT NOT NULL, 
	discount BIGINT NOT NULL, 
	total BIGINT NOT NULL, 
	needs_reconciliation BOOLEAN NOT NULL, 
	comment VARCHAR(1000), 
	PRIMARY KEY (id), 
	UNIQUE (store_id, user_id, idem), 
	CHECK (gross >= 0 and discount >= 0 and total = gross - discount and total >= 0), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	FOREIGN KEY(shift_id) REFERENCES shifts (id)
);
CREATE TABLE variants (
	id VARCHAR(36) NOT NULL, 
	product_id VARCHAR(36) NOT NULL, 
	sku VARCHAR(100) NOT NULL, 
	color VARCHAR(80) NOT NULL, 
	size VARCHAR(40) NOT NULL, 
	barcode VARCHAR(100), 
	PRIMARY KEY (id), 
	UNIQUE (product_id, color, size), 
	FOREIGN KEY(product_id) REFERENCES products (id), 
	UNIQUE (sku), 
	UNIQUE (barcode)
);
CREATE TABLE inventory (
	store_id VARCHAR(36) NOT NULL, 
	variant_id VARCHAR(36) NOT NULL, 
	qty BIGINT NOT NULL, 
	reserved BIGINT NOT NULL, 
	in_transit BIGINT NOT NULL, 
	min_qty BIGINT NOT NULL, 
	cost BIGINT, 
	UNIQUE (store_id, variant_id), 
	CHECK (reserved >= 0 and in_transit >= 0 and min_qty >= 0 and (cost is null or cost >= 0)), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(variant_id) REFERENCES variants (id)
);
CREATE TABLE inventory_movements (
	id VARCHAR(36) NOT NULL, 
	store_id VARCHAR(36) NOT NULL, 
	variant_id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(30) NOT NULL, 
	delta BIGINT NOT NULL, 
	created BIGINT NOT NULL, 
	document_id VARCHAR(36), 
	comment VARCHAR(1000), 
	PRIMARY KEY (id), 
	FOREIGN KEY(store_id) REFERENCES stores (id), 
	FOREIGN KEY(variant_id) REFERENCES variants (id), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);
CREATE TABLE payments (
	id VARCHAR(36) NOT NULL, 
	sale_id VARCHAR(36) NOT NULL, 
	method VARCHAR(20) NOT NULL, 
	amount BIGINT NOT NULL, 
	PRIMARY KEY (id), 
	CHECK (amount > 0), 
	FOREIGN KEY(sale_id) REFERENCES sales (id)
);
CREATE TABLE sale_items (
	id VARCHAR(36) NOT NULL, 
	sale_id VARCHAR(36) NOT NULL, 
	variant_id VARCHAR(36) NOT NULL, 
	qty BIGINT NOT NULL, 
	price BIGINT NOT NULL, 
	discount BIGINT NOT NULL, 
	cost BIGINT, 
	PRIMARY KEY (id), 
	CHECK (qty > 0 and price >= 0 and discount >= 0 and discount <= qty * price), 
	FOREIGN KEY(sale_id) REFERENCES sales (id), 
	FOREIGN KEY(variant_id) REFERENCES variants (id)
);
CREATE TABLE stock_receipt_items (
	id VARCHAR(36) NOT NULL, 
	receipt_id VARCHAR(36) NOT NULL, 
	variant_id VARCHAR(36) NOT NULL, 
	qty BIGINT NOT NULL, 
	cost BIGINT, 
	PRIMARY KEY (id), 
	CHECK (qty > 0), 
	FOREIGN KEY(receipt_id) REFERENCES stock_receipts (id), 
	FOREIGN KEY(variant_id) REFERENCES variants (id)
);
CREATE INDEX ix_notifications_sent_next_attempt ON notifications (sent, next_attempt);
CREATE INDEX ix_sessions_expires ON sessions (expires);
CREATE INDEX ix_shifts_business_date_store_id ON shifts (business_date, store_id);
CREATE INDEX ix_daily_reports_store_id_created ON daily_reports (store_id, created);
CREATE INDEX ix_sales_store_id_created ON sales (store_id, created);
CREATE INDEX ix_inventory_movements_store_id_created ON inventory_movements (store_id, created);
CREATE INDEX ix_sale_items_sale_id ON sale_items (sale_id);
COMMIT;
