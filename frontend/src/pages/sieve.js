import {el} from '../dom.js';
import {mill} from '../mill-api.js';
import {binNames, decisions, zeroModes} from '../mill-state.js';
import {actionForm, input, mayWrite, numbers, select} from '../weights.js';
import {dataView, status, titleBlock} from '../widgets.js';
import {layers} from '../components/layers.js';
import {pill} from '../components/state-pill.js';

const fields = ['fine_g', 'medium_g', 'coarse_g', 'foreign_g'];
const standardFields = [
  ['fine', '细粒'], ['medium', '中粒'], ['coarse', '粗粒'],
];

function shortTime(value) {
  if (!value) return '—';
  return String(value).replace('T', ' ').replace(/\.\d+.*$/, '').replace(/:00$/, '');
}

function currentLocalInput() {
  const now = new Date();
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
  return now.toISOString().slice(0, 16);
}

export async function sieve(root, role) {
  const capture = el('div', {});
  const standardCapture = el('div', {});
  const reportList = el('div', {class: 'folds'});
  const driftPanel = el('div', {class: 'records'});
  const {lots} = await mill.bay();

  async function load(open) {
    const reports = await mill.reports();
    reportList.replaceChildren(...reports.map(report => el('details',
      {open: open === report.code ? '' : undefined}, el('summary', {}, report.code + ' · ',
        pill(decisions[report.decision] || report.decision, report.decision),
        report.voided ? pill('已作废', 'void') : null,
        report.recalled ? pill('已发料召回', 'recalled') : null),
        layers(fields.map(name => report[name])),
        status('零档说明 ' + zeroModes[report.zero_mode] + ' · 检验员 ' + report.chemist +
          ' · 筛机 ' + (report.machine_code || 'SIEVE-1') + ' · 实测 ' + shortTime(report.tested_at) +
          (report.void_reason ? ' · 作废原因 ' + report.void_reason : '')))));
  }

  async function loadDrift() {
    const data = await mill.drift();
    const outageView = data.outages.length
      ? dataView(data.outages.map(item => ({
          machine: item.machine_code,
          shift: item.shift_code,
          start: shortTime(item.tripped_at),
          end: item.calibrated_at ? shortTime(item.calibrated_at) : '未校准/停机中',
          reason: item.reason,
        })), [
          {name: 'machine', label: '筛机'}, {name: 'shift', label: '班次'},
          {name: 'start', label: '停机起点'}, {name: 'end', label: '校准恢复'},
          {name: 'reason', label: 'CUSUM'},
        ], 'table')
      : status('暂无超过 10 g 的双侧 CUSUM 信号。');

    const recallView = data.recalls.length
      ? dataView(data.recalls.map(item => ({
          ticket: item.ticket_code, lot: item.lot_code, revision: '第 ' + item.sample_revision + ' 版',
          screen: item.screen_code, reason: item.reason,
        })), [
          {name: 'ticket', label: '已发料单'}, {name: 'lot', label: '袋批'},
          {name: 'revision', label: '筛分版'}, {name: 'screen', label: '筛分单'},
          {name: 'reason', label: '召回原因'},
        ], 'table')
      : status('暂无已发料召回标记。');

    const standardRows = data.standards.slice(-12).reverse().map(item => ({
      time: shortTime(item.measured_at),
      machine: item.machine_code,
      shift: item.shift_code,
      fine: item.fine_error_g,
      medium: item.medium_error_g,
      coarse: item.coarse_error_g,
      late: item.late ? '迟到补录' : '按时',
    }));

    driftPanel.replaceChildren(
      el('div', {class: 'record'}, el('h3', {}, '停机区间'), outageView),
      el('div', {class: 'record'}, el('h3', {}, '受影响袋批与召回'),
        status(data.affected_lot_codes.length ? '停锁袋批：' + data.affected_lot_codes.join('、') : '当前无停锁袋批。'),
        recallView),
      el('div', {class: 'record'}, el('h3', {}, '最近标样误差（实测-标称，g）'),
        dataView(standardRows, [
          {name: 'time', label: '实测时间'}, {name: 'machine', label: '筛机'},
          {name: 'shift', label: '班'}, {name: 'fine', label: '细误差'},
          {name: 'medium', label: '中误差'}, {name: 'coarse', label: '粗误差'},
          {name: 'late', label: '落账'},
        ], 'table')),
    );
  }

  if (mayWrite(role)) {
    capture.append(actionForm('screen', [
      input('machine_code', '筛机编号', {value: 'SIEVE-1'}),
      input('tested_at', '筛分实测时间（可空=现在）', {type: 'datetime-local', required: undefined}),
      select('lot', '待检或复筛批', lots.map(item => [item.code, item.code + ' · ' + item.donor_surface])),
      el('div', {class: 'fields'}, fields.map((name, i) => input(name, binNames[i] + '（g）',
        {type: 'number', min: '0', max: '1000', value: i === 3 ? '0' : undefined}))),
      select('zero_mode', '零档说明', Object.entries(zeroModes)),
    ], '签筛分单', async values => {
      const result = await mill.screen(values.get('lot'), {
        ...numbers(values, fields),
        zero_mode: values.get('zero_mode'),
        machine_code: values.get('machine_code') || 'SIEVE-1',
        tested_at: values.get('tested_at') || null,
      });
      await Promise.all([load(result.report.code), loadDrift()]);
      return result.report.code + ' · ' + (decisions[result.report.decision] || result.report.decision);
    }));

    standardCapture.append(
      el('h3', {}, '标样 CUSUM'),
      actionForm('standard-cusum', [
        el('div', {class: 'fields'}, [
          input('machine_code', '筛机', {value: 'SIEVE-1'}),
          input('shift_code', '原班编号', {value: 'SHIFT-1'}),
          input('measured_at', '标样实测时间', {type: 'datetime-local', required: '', value: currentLocalInput()}),
        ]),
        el('div', {class: 'fields'}, standardFields.flatMap(([key, label]) => [
          input(key + '_actual_g', label + '实测 g', {type: 'number', step: 'any', value: '200'}),
          input(key + '_nominal_g', label + '标称 g', {type: 'number', step: 'any', value: '200'}),
        ])),
      ], '落标样并按原班重判', async values => {
        const body = {
          machine_code: values.get('machine_code'),
          shift_code: values.get('shift_code'),
          measured_at: values.get('measured_at'),
        };
        for (const [key] of standardFields) {
          body[key + '_actual_g'] = Number(values.get(key + '_actual_g'));
          body[key + '_nominal_g'] = Number(values.get(key + '_nominal_g'));
        }
        const result = await mill.standard(body.machine_code, body);
        await Promise.all([loadDrift(), load(null)]);
        return result.outages.length
          ? '重判发现停机：' + result.outages.map(item => item.reason).join('；')
          : '已重判，未超过 10 g';
      }),
      actionForm('calibrate-cusum', [
        el('div', {class: 'fields'}, [
          input('cal_machine_code', '校准筛机', {value: 'SIEVE-1'}),
          input('cal_shift_code', '班次', {value: 'SHIFT-1'}),
          input('calibrated_at', '校准完成时间（可空=现在）', {type: 'datetime-local', required: undefined}),
        ]),
      ], '校准并重新起算', async values => {
        const machine = values.get('cal_machine_code');
        const result = await mill.calibrate(machine, {
          shift_code: values.get('cal_shift_code'),
          calibrated_at: values.get('calibrated_at') || null,
        });
        await loadDrift();
        return result.outages.some(item => item.open) ? '仍有未闭合停机区间' : '校准完成，CUSUM 已重新起算';
      }),
    );
  } else {
    capture.append(status('只读角色可从右侧展开筛分单，并查看筛机漂移、停锁和召回。'));
  }

  root.replaceChildren(titleBlock('质量 · 1 kg 样 / 筛机标样', '一公斤筛分与筛机漂移',
      '每班从零起；各档误差扣除 2 g 容许偏差后做双侧累积，任一侧严格超过 10 g 即停机。迟到标样按实测时间补入原班重判。'),
    el('div', {class: 'workspace-split sieve'},
      el('section', {class: 'action'}, el('h2', {}, '落秤记录'), capture, standardCapture),
      el('section', {class: 'ledger'},
        el('h2', {}, '漂移判定与召回'), driftPanel,
        el('h2', {}, '筛分版本'), reportList)));
  await Promise.all([load(null), loadDrift()]);
}
