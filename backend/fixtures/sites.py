"""Fixture sites served locally by run_matrix.

The clean fixture is the false-positive control: a correct small
store. Testify must report ZERO verified findings on it; anything
it reports is a false positive to fix, not to explain away.
"""

from __future__ import annotations

_HEAD = """<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{box-sizing:border-box}
body{font-family:system-ui,sans-serif;color:#14202e;background:#fff;
margin:0 auto;max-width:880px;padding:24px;line-height:1.55}
a{color:#0b4f8a} button,.btn{min-height:48px;min-width:48px;
padding:12px 20px;font-size:16px;background:#0b4f8a;color:#fff;
border:0;border-radius:8px;cursor:pointer}
input,select{min-height:48px;font-size:16px;padding:10px;
border:1px solid #5a6b7c;border-radius:8px;max-width:100%}
label{display:block;margin:14px 0 6px;font-weight:600}
nav a{display:inline-block;padding:14px 10px}
img{max-width:100%}
</style>"""

CLEAN_HOME = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>Clean Corner Store</title></head><body>
<header><nav>
<a href="/">Home page</a><a href="/about">About the store</a>
<a href="/checkout">Checkout page</a></nav></header>
<main>
<h1>Clean Corner Store</h1>
<p>Everyday goods, clear prices, honest delivery times.</p>
<img src="/pixel.svg" alt="Illustration of the store front" width="120" height="60">
<h2>Search the catalogue</h2>
<form id="search-form">
<label for="search-input">Search products</label>
<input id="search-input" name="q" type="search" autocomplete="off">
<button id="search-button" type="submit">Search products</button>
<p id="search-status" role="status"></p>
</form>
<h2>Featured item</h2>
<p>Notebook — $12.00 each.</p>
<form id="cart-form">
<label for="quantity">Quantity</label>
<input id="quantity" name="quantity" type="number" min="1" max="99" value="1">
<button id="add-button" type="submit">Add notebook to cart</button>
<p id="cart-status" role="status"></p>
</form>
<h2>Newsletter</h2>
<form id="news-form">
<label for="email">Email address</label>
<input id="email" name="email" type="email" autocomplete="email">
<button id="subscribe-button" type="submit">Subscribe to newsletter</button>
<p id="news-status" role="status"></p>
</form>
</main>
<footer><p>Clean Corner Store. Support line
<span dir="ltr">+20 100 123 4567</span>.</p></footer>
<script>
const status=(id,text)=>{{document.getElementById(id).textContent=text;}};
document.getElementById('search-form').addEventListener('submit',async(e)=>{{
 e.preventDefault();
 const q=document.getElementById('search-input').value.trim();
 status('search-status','Searching...');
 try{{
  const r=await fetch('/api/search?q='+encodeURIComponent(q));
  if(!r.ok) throw new Error('bad status');
  const d=await r.json();
  status('search-status','Found '+d.results.length+' result(s) for your search.');
 }}catch(err){{
  status('search-status','Search failed. Please check your connection and try again.');
 }}
}});
document.getElementById('cart-form').addEventListener('submit',(e)=>{{
 e.preventDefault();
 const q=Number(document.getElementById('quantity').value);
 if(!Number.isInteger(q)||q<1||q>99){{
  status('cart-status','Quantity must be between 1 and 99.');
  return;
 }}
 status('cart-status','Added '+q+' notebook(s). Total $'+(q*12).toFixed(2)+'.');
}});
document.getElementById('news-form').addEventListener('submit',(e)=>{{
 e.preventDefault();
 const v=document.getElementById('email').value.trim();
 if(!/^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(v)){{
  status('news-status','Please enter a valid email address.');
  return;
 }}
 status('news-status','Thanks — please confirm from your inbox.');
}});
</script></body></html>"""

CLEAN_ABOUT = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>About — Clean Corner Store</title></head><body>
<header><nav><a href="/">Home page</a>
<a href="/checkout">Checkout page</a></nav></header>
<main><h1>About the store</h1>
<p>We sell notebooks and pens, delivered in two working days.</p>
<h2>Delivery</h2><p>Orders placed before noon ship the same day.</p>
</main></body></html>"""

CLEAN_CHECKOUT = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>Checkout — Clean Corner Store</title></head><body>
<header><nav><a href="/">Home page</a>
<a href="/about">About the store</a></nav></header>
<main><h1>Checkout</h1>
<p>One notebook in your cart.</p>
<form id="checkout-form">
<label for="co-quantity">Quantity</label>
<input id="co-quantity" name="quantity" type="number" min="1" max="99" value="1">
<label for="co-name">Full name</label>
<input id="co-name" name="name" type="text" autocomplete="name">
<button id="place-order" type="submit">Place order</button>
<p id="order-total">Total $12.00</p>
<p id="order-status" role="status"></p>
</form></main>
<script>
let placed=false;
const qty=document.getElementById('co-quantity');
qty.addEventListener('input',()=>{{
 const q=Number(qty.value);
 document.getElementById('order-total').textContent=
  (Number.isInteger(q)&&q>=1)?'Total $'+(q*12).toFixed(2):
  'Enter a quantity of at least 1.';
}});
document.getElementById('checkout-form').addEventListener('submit',(e)=>{{
 e.preventDefault();
 if(placed) return;
 const q=Number(qty.value);
 if(!Number.isInteger(q)||q<1){{
  document.getElementById('order-status').textContent=
   'Quantity must be at least 1.';
  return;
 }}
 placed=true;
 document.getElementById('place-order').disabled=true;
 document.getElementById('order-status').textContent=
  'Order confirmed. Thank you.';
}});
</script></body></html>"""

RTL_HOME = f"""<!doctype html><html lang="ar" dir="rtl"><head>{_HEAD}
<title>متجر النور</title></head><body>
<header><nav><a href="/">الصفحة الرئيسية</a>
<a href="/about">عن المتجر</a></nav></header>
<main><h1>متجر النور</h1>
<p>منتجات يومية بأسعار واضحة وتوصيل سريع داخل مصر.</p>
<h2>ابحث في المنتجات</h2>
<form id="search-form">
<label for="search-input">ابحث عن منتج</label>
<input id="search-input" name="q" type="search">
<button id="search-button" type="submit">ابحث الآن</button>
<p id="search-status" role="status"></p>
</form>
<p>للدعم اتصل بنا: <span dir="ltr">+20 100 123 4567</span></p>
<p>آخر تحديث: <span dir="ltr">2026-12-26</span></p>
</main>
<script>
document.getElementById('search-form').addEventListener('submit',async(e)=>{{
 e.preventDefault();
 const st=document.getElementById('search-status');
 st.textContent='جاري البحث...';
 try{{
  const r=await fetch('/api/search?q=x');
  if(!r.ok) throw new Error('bad');
  st.textContent='وجدنا نتائج مطابقة لبحثك.';
 }}catch(err){{ st.textContent='تعذر البحث، تحقق من الاتصال وحاول مرة أخرى.'; }}
}});
</script></body></html>"""

RTL_ABOUT = f"""<!doctype html><html lang="ar" dir="rtl"><head>{_HEAD}
<title>عن المتجر</title></head><body>
<header><nav><a href="/">الصفحة الرئيسية</a></nav></header>
<main><h1>عن المتجر</h1><p>نوصل خلال يومين عمل.</p></main>
</body></html>"""

SPA_HOME = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>SPA Fixture</title></head><body>
<div id="app"></div>
<script>
const app=document.getElementById('app');
function render(){{
 const route=location.hash||'#/';
 if(route==='#/about'){{
  app.innerHTML='<main><h1>About this app</h1><p>A single-page app.</p>'+
   '<nav><a href="#/">Home page</a></nav></main>';
  return;
 }}
 app.innerHTML='<main><h1>SPA Fixture Home</h1>'+
  '<p>Rendered by JavaScript after load.</p>'+
  '<nav><a href="#/about">About this app</a></nav>'+
  '<h2>Counter</h2><button id="inc" type="button">Increase counter</button>'+
  '<p id="count" role="status">Count 0</p></main>';
 let n=0;
 document.getElementById('inc').addEventListener('click',()=>{{
  n+=1;document.getElementById('count').textContent='Count '+n;
 }});
}}
addEventListener('hashchange',render);render();
</script></body></html>"""

GATED_HOME = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>Gated Fixture</title></head><body>
<main id="gate"><h1>Choose your country</h1>
<p>Select your country to continue shopping.</p>
<button type="button" data-country="Egypt">Egypt</button>
<button type="button" data-country="UAE">United Arab Emirates</button>
</main>
<main id="content" hidden><h1>Gated Store Home</h1>
<p>Welcome. Prices shown for your country.</p>
<nav><a href="/about">About the gated store</a></nav></main>
<script>
document.querySelectorAll('[data-country]').forEach(b=>{{
 b.addEventListener('click',()=>{{
  document.getElementById('gate').hidden=true;
  document.getElementById('content').hidden=false;
 }});
}});
</script></body></html>"""

GATED_ABOUT = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>About — Gated</title></head><body>
<main><h1>About the gated store</h1><p>Behind the gate.</p>
<nav><a href="/">Home page</a></nav></main></body></html>"""

SLOW_HOME = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>Slow Fixture</title></head><body>
<main><h1>Slow Fixture</h1>
<p>Search answers after a deliberate delay.</p>
<h2>Search</h2>
<form id="search-form">
<label for="search-input">Search products</label>
<input id="search-input" name="q" type="search">
<button id="search-button" type="submit">Search products</button>
<p id="search-status" role="status"></p>
</form></main>
<script>
document.getElementById('search-form').addEventListener('submit',async(e)=>{{
 e.preventDefault();
 const st=document.getElementById('search-status');
 st.textContent='Searching...';
 try{{
  const r=await fetch('/api/slow-search');
  if(!r.ok) throw new Error('bad');
  st.textContent='Found 3 result(s).';
 }}catch(err){{ st.textContent='Search failed. Please try again.'; }}
}});
</script></body></html>"""

FORM_HOME = f"""<!doctype html><html lang="en"><head>{_HEAD}
<title>Form Fixture</title></head><body>
<header><nav><a href="/">Home page</a>
<a href="/checkout">Checkout page</a></nav></header>
<main><h1>Form Fixture</h1>
<h2>Profile</h2>
<form id="profile-form">
<label for="name">Full name</label>
<input id="name" name="name" type="text" autocomplete="name">
<label for="phone">Phone number</label>
<input id="phone" name="phone" type="tel" autocomplete="tel">
<label for="age">Age</label>
<input id="age" name="age" type="number" min="0" max="120">
<button id="save-button" type="submit">Save profile</button>
<p id="profile-status" role="status"></p>
</form></main>
<script>
document.getElementById('profile-form').addEventListener('submit',(e)=>{{
 e.preventDefault();
 const age=Number(document.getElementById('age').value);
 const st=document.getElementById('profile-status');
 if(document.getElementById('age').value!==''&&
    (!Number.isInteger(age)||age<0||age>120)){{
  st.textContent='Age must be between 0 and 120.';return;
 }}
 st.textContent='Profile saved.';
}});
</script></body></html>"""

PIXEL_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="120" '
             'height="60"><rect width="120" height="60" '
             'fill="#0b4f8a"/></svg>')

# name -> {path: (content_type, body)}
SITES: dict[str, dict[str, tuple[str, str]]] = {
    "clean": {
        "/": ("text/html; charset=utf-8", CLEAN_HOME),
        "/about": ("text/html; charset=utf-8", CLEAN_ABOUT),
        "/checkout": ("text/html; charset=utf-8", CLEAN_CHECKOUT),
        "/pixel.svg": ("image/svg+xml", PIXEL_SVG),
    },
    "rtl_arabic": {
        "/": ("text/html; charset=utf-8", RTL_HOME),
        "/about": ("text/html; charset=utf-8", RTL_ABOUT),
    },
    "spa": {"/": ("text/html; charset=utf-8", SPA_HOME)},
    "gated": {
        "/": ("text/html; charset=utf-8", GATED_HOME),
        "/about": ("text/html; charset=utf-8", GATED_ABOUT),
    },
    "slow": {"/": ("text/html; charset=utf-8", SLOW_HOME)},
    "form_checkout": {
        "/": ("text/html; charset=utf-8", FORM_HOME),
        "/checkout": ("text/html; charset=utf-8", CLEAN_CHECKOUT),
    },
}
