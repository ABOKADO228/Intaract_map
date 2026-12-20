import { useRef, useState } from 'react';
import { readFormDraft, writeFormDraft } from './form_drafts';

// Persist in input handlers, before a reload or Android process shutdown can lose a render.
export function useFormDraft(key, defaults, fieldsToStore = values => values) {
    function load() {
        try { return { key, values: readFormDraft(localStorage, key, defaults), error: '' }; }
        catch (error) { return { key, values: { ...defaults }, error: error.message }; }
    }
    const [record, setRecord] = useState(load);
    const latest = useRef(record);
    // A server change switches its drafts before committing the next render.
    if (record.key !== key) setRecord(load());

    function update(patch) {
        const previous = latest.current.key === key ? latest.current.values : record.values;
        const values = { ...previous, ...(typeof patch === 'function' ? patch(previous) : patch) };
        let next;
        try {
            writeFormDraft(localStorage, key, fieldsToStore(values));
            next = { key, values, error: '' };
        } catch (error) { next = { key, values, error: error.message }; }
        latest.current = next;
        setRecord(next);
    }
    return [record.values, update, record.error];
}
