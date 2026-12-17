"""Refresh from non-overlapping monthly exports. Run from the project folder."""
# %%
from pathlib import Path
import argparse
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_percentage_error

def load_sales(root, end):
    """Normalize source layouts before joining. Dates are Sydney local time."""
    master = pd.read_csv(root/'Product_List.csv').set_index('product_name')
    names = {s.lower(): s for s in master.index}
    names.update({'capuccino':'Cappuccino', 'cappucino':'Cappuccino',
                  'butter chkn wrap':'Butter Chicken Wrap',
                  'samosa (2pcs)':'Samosa (2 pc)', 'samosa 2pc':'Samosa (2 pc)'})
    def standard(series):
        result = series.str.strip().str.lower().map(names)
        if result.isna().any():
            raise ValueError(f'Check product aliases: {series[result.isna()].unique()}')
        return result

    def read(pattern):
        pieces = []
        for path in sorted(root.glob(pattern)):
            if path.suffix == '.xlsx':
                part = pd.read_excel(path, header=3)
                part = part[part['Receipt #'].ne('GRAND TOTAL')].dropna(how='all')
            else:
                part = pd.read_csv(path)
            pieces.append(part)
        return pd.concat(pieces, ignore_index=True)

    audit = {}
    def scope(frame, label):
        audit[label+' input'] = len(frame)
        audit[label+' after cutoff'] = int((frame.date > end).sum())
        frame = frame[frame.date <= end]
        audit[label+' exact copies'] = int(frame.duplicated().sum())
        return frame.drop_duplicates().copy()

    old = read('POS_Export*.xlsx')
    old['date'] = pd.to_datetime(old.Date, format='%d/%m/%Y')
    old = scope(old, 'Legacy')
    new = read('POS_Export*.csv')
    # Slash dates follow the US order here. 06/01 sits between June 1 receipts.
    new['date'] = pd.to_datetime(new.sale_date.where(~new.sale_date.str.contains('/')),
                                 format='%Y-%m-%d').fillna(
        pd.to_datetime(new.sale_date.where(new.sale_date.str.contains('/')), format='%m/%d/%Y'))
    new = scope(new, 'Modern')
    def dollars(s):
        return s.astype(str).str.replace('$','',regex=False).astype(float)

    def pos(d, legacy):
        fields = (['Receipt #','Time','Item','Qty','Unit Price','Line Total'] if legacy else
                  ['order_ref','sale_time','item_name','quantity','price','net_amount'])
        ref, clock, item, qty, price, total = [d[k] for k in fields]
        clock = pd.to_datetime(clock,format='%H:%M' if legacy else '%I:%M %p')
        amount = dollars(total)
        extended = qty*dollars(price)
        discount = extended*d['Discount %']/100 if legacy else d.discount_amt
        expected = (extended-discount).round(2)
        assert (amount-expected).abs().dropna().le(.011).all()
        assert ref.str.endswith('-R').eq(qty.lt(0)).all()
        product = standard(item)
        if not legacy:
            assert (d.sku.isna() | d.sku.eq(product.map(master.product_id))).all()
        return pd.DataFrame(dict(date=d.date,time=clock.dt.strftime('%H:%M'),
            order_id=ref,source='legacy' if legacy else 'modern',channel='Store',
            product=product,units=qty,sales=amount.fillna(expected),fee=0.,
            receipts=amount.fillna(expected),reconstructed=amount.isna()))
    store = pd.concat([pos(old,True),pos(new,False)], ignore_index=True)
    audit['POS totals filled'] = int(store.reconstructed.sum())
    audit['Missing legacy categories'] = int(old.Category.isna().sum())
    audit['Missing modern SKUs'] = int(new.sku.isna().sum())

    web = read('Online_Orders*.csv')
    stamp = pd.to_datetime(web['Order Date/Time'],format='%d %b %Y %H:%M')
    web['date'],web['time'] = stamp.dt.normalize(),stamp.dt.strftime('%H:%M')
    web = scope(web,'Apps').rename(columns={'Order ID':'order_id'})
    assert web.order_id.is_unique
    audit.update(web.Status.value_counts().to_dict())
    web = web[web.Status.eq('Completed')].copy()
    web['reconstructed'] = web.Payout.isna()
    audit['Payouts filled'] = int(web.reconstructed.sum())
    web['Payout'] = web.Payout.fillna(web['Gross Sales']-web['Platform Fee'])
    # Split baskets before assigning money. Cumulative rounding preserves every cent.
    lines = web.assign(entry=web.Items.str.split(';')).explode('entry').reset_index(drop=True)
    parts = lines.entry.str.extract(r'^\s*(\d+)x\s+(.+)$')
    lines['units'] = parts[0].astype(int)
    lines['product'] = standard(parts[1])
    weight = lines.units*lines['product'].map(master.unit_price_aud)
    key = lines.order_id
    fraction = weight.groupby(key).cumsum()/weight.groupby(key).transform('sum')
    for field, target in [('Gross Sales','sales'),('Platform Fee','fee'),('Payout','receipts')]:
        running = (100*lines[field]*fraction).round()
        lines[target] = running.sub(running.groupby(key).shift(fill_value=0))/100
        check = lines.groupby('order_id')[target].sum()
        assert np.allclose(check,web.set_index('order_id').loc[check.index,field],atol=.001)
    lines['source'],lines['channel'] = 'app',lines.Platform
    tidy = pd.concat([store,lines[store.columns]],ignore_index=True)
    tidy['units'] = tidy.units.astype(int)
    tidy['product_id'] = tidy['product'].map(master.product_id)
    tidy['category'] = tidy['product'].map(master.category)
    tidy['closure_check'] = tidy.date.dt.strftime('%m-%d').eq('12-25')
    tidy = tidy.sort_values(['date','time','order_id']).reset_index(drop=True)
    tidy['line'] = tidy.groupby('order_id').cumcount()+1
    assert not tidy.isna().any().any()
    assert tidy.groupby('order_id').date.nunique().max()==1
    assert store.date.max()==end and web.date.max()==end, 'Check final day coverage'
    return tidy, pd.Series(audit,name='rows')
# %%
def summarize(df):
    daily = df.groupby('date').sales.sum().asfreq('D')
    assert daily.notna().all(), 'Investigate missing dates before forecasting'
    products = df.groupby('product')[['sales','units']].sum().sort_values('sales')
    apps = df.groupby('channel')[['sales','fee','receipts']].sum()
    apps['fee_pct'] = 100*apps.fee/apps.sales
    # A multi-item ticket counts once. Negative reversals do not create visits.
    visits = df[df.units.gt(0)].drop_duplicates('order_id').copy()
    visits['hour'] = visits.time.str[:2].astype(int)
    visits['dow'] = visits.date.dt.weekday
    counts = visits.groupby(['hour','dow']).size().unstack(fill_value=0)
    traffic = counts.div(daily.index.weekday.value_counts().sort_index(),axis=1)
    seasons = {12:'Summer',1:'Summer',2:'Summer',3:'Autumn',4:'Autumn',5:'Autumn',
               6:'Winter',7:'Winter',8:'Winter',9:'Spring',10:'Spring',11:'Spring'}
    seasonal = daily.groupby(daily.index.month.map(seasons),sort=False).agg(['sum','mean','size'])
    seasonal['orders_per_day'] = visits.groupby(visits.date.dt.month.map(seasons)).size()/seasonal['size']
    return daily,products,apps,traffic,seasonal
# %%
def predict(history):
    """Estimate a separate recent sales level for each weekday."""
    start = history.index.max()+pd.Timedelta(days=1)
    future = pd.date_range(start,start+pd.offsets.MonthEnd(0))
    recent = history.tail(56)
    recent = recent[recent.index.strftime('%m-%d')!='12-25']
    def design(index):
        return np.eye(7)[index.weekday]
    model = LinearRegression(fit_intercept=False).fit(design(recent.index), recent)
    y = pd.Series(model.predict(design(future)),index=future,name='forecast')
    y.loc[future.strftime('%m-%d')=='12-25'] = 0
    return y.round(2)

def validate(daily):
    # Each origin sees only earlier dates. Compare with last month's daily rate.
    rows = []
    for start in daily.resample('MS').sum().index[-6:]:
        past = daily[daily.index<start]
        projected = predict(past)
        rows.append([start,daily.loc[projected.index].sum(),projected.sum(),
                     past.resample('MS').mean().iloc[-1]*len(projected)])
    test = pd.DataFrame(rows,columns=['month','actual','regression','baseline']).set_index('month')
    for col in ['regression','baseline']:
        print(col, 'MAPE %.2f%% | MAE A$%.0f' % (
            100*mean_absolute_percentage_error(test.actual,test[col]),
            (test.actual-test[col]).abs().mean()))
    return test,predict(daily)
# %%
INK,TEAL,PALE,GOLD = '#18354a','#007b73','#a3c9c4','#c75b24'
days = 'Mon Tue Wed Thu Fri Sat Sun'.split()
def canvas(title,sub,height=4.9):
    fig,ax = plt.subplots(figsize=(10,height))
    fig.subplots_adjust(left=.10,right=.96,bottom=.15,top=1-.98/height)
    fig.text(.04,1-.38/height,title,fontsize=17,weight='bold',color=INK)
    fig.text(.04,1-.68/height,sub,fontsize=10,color='#476477')
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0,colors=INK,pad=7)
    ax.set_axisbelow(True)
    ax.grid(axis='y',color='#e4ecee')
    return fig,ax

def charts(daily,products,apps,traffic,seasonal,test,y,out):
    out.mkdir(exist_ok=True)
    def save(name):
        fig.savefig(out/(name+'.png'),dpi=180,facecolor='white')
        plt.close(fig)
    months = daily.resample('MS').sum()
    fig,ax = canvas('Monthly sales and next month’s outlook',
                    'A$ thousands   /   Store sales after discounts and returns plus completed delivery sales before fees')
    values = [*months.values,y.sum()]
    bars = ax.bar(range(len(values)),np.array(values)/1000,color=[TEAL]*len(months)+[GOLD],width=.68)
    ax.bar_label(bars,fmt='%.1f',padding=4,color=INK)
    ax.set_ylim(0,max(values)*.00116)
    ax.set_xticks(range(len(values)),[d.strftime('%b\n%y') for d in months.index]+[y.index[0].strftime('%b\nPlan')])
    save('01_monthly')
    fig,ax = canvas('Which products bring in the most money?',
        'Annual sales in A$   /   Net units at right   /   Delivery basket values are allocated estimates',6.8)
    fig.subplots_adjust(left=.25,right=.89,bottom=.06)
    ax.grid(False)
    bars = ax.barh(products.index, products.sales,color=[PALE]*(len(products)-3)+[TEAL]*3)
    ax.bar_label(bars,labels=[f'${v:,.0f}' for v in products.sales],padding=5,color=INK)
    ax.set_xlim(0,products.sales.max()*1.19)
    ax.set_xticks([])
    for i,n in enumerate(products.units):
        ax.text(1.075,i,f'{n:,}',ha='right',va='center',transform=ax.get_yaxis_transform(),color=INK,weight='bold')
    ax.text(1.075,.99,'UNITS',transform=ax.transAxes,ha='right',fontsize=9,color=TEAL)
    save('02_menu')
    fig,ax = canvas('Sales by day of the week','Average A$ per calendar day   /   Labels below each day show average orders')
    avg = daily.groupby(daily.index.weekday).mean()
    bars = ax.bar(days,avg,color=[TEAL if x==avg.max() else PALE for x in avg],width=.62)
    ax.bar_label(bars,labels=[f'${v:,.0f}' for v in avg],padding=5,color=INK)
    ax.set_xticks(range(7),[f'{day}\n{n:.0f} orders' for day,n in zip(days,traffic.sum())])
    ax.set_ylim(0,avg.max()*1.16)
    save('03_weekdays')
    fig,ax = canvas('When do orders arrive?','Average orders per hour by weekday   /   Sydney time, all channels   /   Darker cells mean more orders',7.1)
    fig.subplots_adjust(bottom=.06,top=.80)
    ax.grid(False)
    ax.imshow(traffic,cmap='GnBu',aspect='auto',vmin=0)
    ax.set_xticks(range(7),days)
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(traffic)),[f'{h:02}:00' for h in traffic.index])
    for (i,j),v in np.ndenumerate(traffic.values):
        ax.text(j,i,f'{v:.1f}',ha='center',va='center',color='white' if v>traffic.values.max()*.62 else INK)
    save('04_hours')
    fig,ax = canvas('What the delivery apps pay the café','A$ per platform   /   Teal shows payouts, orange shows platform fees   /   Before food and labour costs')
    web = apps.drop('Store').sort_values('receipts')
    fig.subplots_adjust(left=.15,bottom=.10)
    ax.grid(False)
    ax.set_xticks([])
    for field,left,color in [('receipts',0,TEAL),('fee',web.receipts,GOLD)]:
        bars = ax.barh(web.index,web[field],left=left,height=.55,color=color)
        ax.bar_label(bars,labels=[f'${v:,.0f}' for v in web[field]],label_type='center',color='white',weight='bold')
    save('05_delivery')
    fig,ax = canvas('How close were the monthly forecasts?',
                    'A$ thousands   /   Each prediction used only data available before that month')
    for col,label,color,marker in [('actual','Actual',INK,'o'),('regression','Weekday regression',TEAL,'s'),('baseline','Previous daily rate',GOLD,'^')]:
        ax.plot(test.index.strftime('%b %Y'),test[col]/1000,marker=marker,color=color,lw=2.4,label=label)
    ax.legend(frameon=False,ncol=3,loc='upper left')
    ax.set_ylim(top=test.max().max()/1000*1.08)
    save('06_backtest')
# %%
def refresh(root,end,out):
    if not end.is_month_end:
        raise ValueError('Supply the last day of a complete month')
    df,audit = load_sales(root,end)
    tables = summarize(df)
    test,y = validate(tables[0])
    out.mkdir(parents=True,exist_ok=True)
    df.to_csv(out/'clean_sales.csv',index=False,float_format='%.2f')
    for name,obj in zip(['audit','daily','products','channels','hourly','seasons','backtest','forecast'],
                        [audit,*tables,test,y]):
        obj.to_csv(out/(name+'.csv'),float_format='%.2f')
    charts(*tables,test,y,out/'charts')
    print(f'{y.index[0]:%B %Y} forecast A${y.sum():,.2f}')
    return df,audit,tables,test,y

if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--raw',type=Path,default=Path('raw'))
    cli.add_argument('--end',default='2026-11-30')
    cli.add_argument('--out',type=Path,default=Path('results'))
    args = cli.parse_args()
    refresh(args.raw,pd.Timestamp(args.end),args.out)
