const tabs = document.querySelector('.gallery-tabs')
const buttons = [...tabs.querySelectorAll('button')]
const panels = buttons.map(button => document.getElementById(button.dataset.view))

function selectView(panel) {
  buttons.forEach((button, index) => {
    const selected = panels[index] === panel
    button.setAttribute('aria-selected', String(selected))
    button.tabIndex = selected ? 0 : -1
    panels[index].hidden = !selected
  })
}

function viewFromHash() {
  return panels.find(panel => '#' + panel.id === location.hash)
}

tabs.setAttribute('role', 'tablist')
buttons.forEach((button, index) => {
  const panel = panels[index]
  button.id = 'tab-' + panel.id
  button.setAttribute('role', 'tab')
  button.setAttribute('aria-controls', panel.id)
  panel.setAttribute('role', 'tabpanel')
  panel.setAttribute('aria-labelledby', button.id)
  button.addEventListener('click', () => selectView(panel))
})
selectView(viewFromHash() ?? panels[0])
tabs.hidden = false

tabs.addEventListener('keydown', event => {
  const current = buttons.indexOf(event.target)
  if (current < 0) return
  const size = buttons.length
  const next = {
    ArrowLeft: (current + size - 1) % size,
    ArrowRight: (current + 1) % size,
    Home: 0,
    End: size - 1,
  }[event.key]
  if (typeof next !== 'number') return
  event.preventDefault()
  selectView(panels[next])
  buttons[next].focus()
})

window.addEventListener('hashchange', () => {
  const panel = viewFromHash()
  if (panel) selectView(panel)
})

// Reveal a panel before native fragment navigation tries to scroll to it.
document.querySelector('a[href="#queue"]').addEventListener('click', () => {
  selectView(document.getElementById('queue'))
})

const lightbox = document.querySelector('.lightbox')
const largeImage = lightbox.querySelector('img')
const title = lightbox.querySelector('h2')
const fullImage = lightbox.querySelector('a')
let trigger

document.addEventListener('click', event => {
  const link = event.target.closest('[data-enlarge]')
  if (!link || typeof lightbox.showModal !== 'function' ||
      event.defaultPrevented || event.button !== 0 ||
      event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return
  event.preventDefault()
  trigger = link
  largeImage.src = link.href
  largeImage.alt = link.querySelector('img').alt
  fullImage.href = link.href
  title.textContent = link.getAttribute('aria-label').replace(/^放大/, '')
  lightbox.showModal()
})

lightbox.addEventListener('close', () => {
  largeImage.removeAttribute('src')
  trigger?.focus({ preventScroll: true })
})

lightbox.addEventListener('click', event => {
  if (event.target !== lightbox) return
  const bounds = lightbox.getBoundingClientRect()
  if (event.clientX < bounds.left || event.clientX > bounds.right ||
      event.clientY < bounds.top || event.clientY > bounds.bottom) lightbox.close()
})

if ('IntersectionObserver' in window && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue
      entry.target.classList.add('is-visible')
      observer.unobserve(entry.target)
    }
  }, { threshold: .15 })
  document.querySelectorAll('.reveal').forEach(element => observer.observe(element))
}
